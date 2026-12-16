"""
Keep trying to create an Always Free Oracle Cloud VM until capacity is available.

Tries VM.Standard.A1.Flex (1 OCPU / 6 GB) first, then VM.Standard.E2.1.Micro.
Retries on "Out of capacity" and "Too many requests". Stops when an instance
is created (or if one is already running), then prints its public IP.

If the account has no public subnet it creates one (VCN, Internet Gateway,
route, ports 22/80/443). If an existing subnet has no internet route, it fixes that.

Needs: ~/.oci/config (API key) and ~/.ssh/oracle_kite.pub (SSH key).
Run:   python deploy/create_vps.py      (after: pip install oci)
"""
import os
import sys
import time
from datetime import datetime

import oci

NAME = "kite-vps"
SSH_PUB = os.path.expanduser("~/.ssh/oracle_kite.pub")
RETRY_SECONDS = 90
SHAPES = [
    ("VM.Standard.A1.Flex", {"ocpus": 1, "memory_in_gbs": 6}),
    ("VM.Standard.E2.1.Micro", None),
]

cfg = oci.config.from_file()
tenancy = cfg["tenancy"]
identity = oci.identity.IdentityClient(cfg)
compute = oci.core.ComputeClient(cfg)
network = oci.core.VirtualNetworkClient(cfg)


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def public_ip(instance_id):
    for att in compute.list_vnic_attachments(tenancy, instance_id=instance_id).data:
        vnic = network.get_vnic(att.vnic_id).data
        if vnic.public_ip:
            return vnic.public_ip
    return None


def existing_instance():
    for inst in compute.list_instances(tenancy).data:
        if inst.lifecycle_state in ("PROVISIONING", "STARTING", "RUNNING"):
            return inst
    return None


def wait_available(getter, ocid):
    oci.wait_until(network, getter(ocid), "lifecycle_state", "AVAILABLE", max_wait_seconds=300)


def ensure_internet_route(subnet):
    """Make sure the subnet routes 0.0.0.0/0 to an Internet Gateway; fix it if not."""
    rt = network.get_route_table(subnet.route_table_id).data
    for r in rt.route_rules:
        if r.destination == "0.0.0.0/0" and ".internetgateway." in r.network_entity_id:
            return
    igws = [g for g in network.list_internet_gateways(tenancy, vcn_id=subnet.vcn_id).data
            if g.lifecycle_state == "AVAILABLE"]
    if igws:
        igw = igws[0]
        if not igw.is_enabled:
            network.update_internet_gateway(igw.id, oci.core.models.UpdateInternetGatewayDetails(is_enabled=True))
    else:
        igw = network.create_internet_gateway(oci.core.models.CreateInternetGatewayDetails(
            compartment_id=tenancy, vcn_id=subnet.vcn_id, is_enabled=True, display_name="kite-igw")).data
        wait_available(network.get_internet_gateway, igw.id)
    # Use a fresh route table: the default one may be locked (e.g. used for IGW ingress routing).
    new_rt = network.create_route_table(oci.core.models.CreateRouteTableDetails(
        compartment_id=tenancy, vcn_id=subnet.vcn_id, display_name="kite-public-rt",
        route_rules=[oci.core.models.RouteRule(destination="0.0.0.0/0", destination_type="CIDR_BLOCK",
                                               network_entity_id=igw.id)])).data
    wait_available(network.get_route_table, new_rt.id)
    network.update_subnet(subnet.id, oci.core.models.UpdateSubnetDetails(route_table_id=new_rt.id))
    log(f"Fixed internet route for {subnet.display_name}")


def ensure_ports_open(subnet, ports=(22, 80, 443)):
    """Allow inbound TCP on SSH (22) and HTTP/HTTPS (80/443, for the tap-to-login callback)."""
    def is_open(port):
        for sl_id in subnet.security_list_ids:
            for r in network.get_security_list(sl_id).data.ingress_security_rules:
                pr = r.tcp_options.destination_port_range if r.tcp_options else None
                if r.protocol in ("6", "all") and (pr is None or pr.min <= port <= pr.max):
                    return True
        return False

    missing = [p for p in ports if not is_open(p)]
    if not missing:
        return
    sl = network.get_security_list(subnet.security_list_ids[0]).data
    rules = sl.ingress_security_rules + [oci.core.models.IngressSecurityRule(
        protocol="6", source="0.0.0.0/0",
        tcp_options=oci.core.models.TcpOptions(destination_port_range=oci.core.models.PortRange(min=p, max=p)))
        for p in missing]
    network.update_security_list(sl.id, oci.core.models.UpdateSecurityListDetails(ingress_security_rules=rules))
    log(f"Opened ports {missing} in security list")


def create_network():
    """Brand-new account: build VCN + Internet Gateway + route + public subnet."""
    log("No public subnet found - creating network (VCN, gateway, public subnet)...")
    vcn = network.create_vcn(oci.core.models.CreateVcnDetails(
        compartment_id=tenancy, cidr_blocks=["10.0.0.0/16"], display_name="kite-vcn", dns_label="kitevcn")).data
    wait_available(network.get_vcn, vcn.id)
    subnet = network.create_subnet(oci.core.models.CreateSubnetDetails(
        compartment_id=tenancy, vcn_id=vcn.id, cidr_block="10.0.0.0/24", display_name="kite-public-subnet",
        dns_label="public", prohibit_public_ip_on_vnic=False)).data
    wait_available(network.get_subnet, subnet.id)
    return network.get_subnet(subnet.id).data


def pick_subnet():
    subnets = [s for s in network.list_subnets(tenancy).data
               if s.lifecycle_state == "AVAILABLE" and not s.prohibit_public_ip_on_vnic]
    subnet = subnets[0] if subnets else create_network()
    ensure_internet_route(subnet)
    ensure_ports_open(subnet)
    return subnet


def pick_image(shape):
    imgs = compute.list_images(
        tenancy,
        operating_system="Canonical Ubuntu",
        operating_system_version="24.04",
        shape=shape,
        sort_by="TIMECREATED",
        sort_order="DESC",
    ).data
    imgs = [i for i in imgs if "Minimal" not in i.display_name]
    return imgs[0] if imgs else None


def wait_for_auth():
    """New API keys / an in-progress account upgrade can give 401 for a while."""
    while True:
        try:
            compute.list_instances(tenancy, limit=1)
            return
        except oci.exceptions.ServiceError as e:
            if e.status != 401:
                raise
            log("compute API not authorized yet (401), waiting...")
            time.sleep(RETRY_SECONDS)


def main():
    wait_for_auth()
    inst = existing_instance()
    if inst:
        log(f"Instance already exists: {inst.display_name} ({inst.lifecycle_state}, {inst.shape})")
        finish(inst.id)
        return

    ad = identity.list_availability_domains(tenancy).data[0].name
    subnet = pick_subnet()
    ssh_key = open(SSH_PUB).read().strip()
    images = {shape: pick_image(shape) for shape, _ in SHAPES}
    log(f"AD={ad}  subnet={subnet.display_name}")
    for shape, img in images.items():
        log(f"{shape}: image={img.display_name if img else 'NONE'}")

    attempt = 0
    while True:
        attempt += 1
        for shape, shape_cfg in SHAPES:
            img = images[shape]
            if not img:
                continue
            details = oci.core.models.LaunchInstanceDetails(
                compartment_id=tenancy,
                availability_domain=ad,
                display_name=NAME,
                shape=shape,
                shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(**shape_cfg) if shape_cfg else None,
                source_details=oci.core.models.InstanceSourceViaImageDetails(image_id=img.id),
                create_vnic_details=oci.core.models.CreateVnicDetails(subnet_id=subnet.id, assign_public_ip=True),
                metadata={"ssh_authorized_keys": ssh_key},
            )
            try:
                inst = compute.launch_instance(details).data
                log(f"SUCCESS on attempt {attempt}: {shape} -> {inst.id}")
                finish(inst.id)
                return
            except oci.exceptions.ServiceError as e:
                if e.status == 500 and "capacity" in e.message.lower():
                    log(f"attempt {attempt}: {shape} out of capacity")
                elif e.status in (429, 401):
                    log(f"attempt {attempt}: {e.status} {e.code}, backing off")
                    time.sleep(RETRY_SECONDS)
                elif e.status == 400 and "LimitExceeded" in (e.code or ""):
                    log(f"attempt {attempt}: {shape} limit exceeded ({e.message})")
                else:
                    log(f"attempt {attempt}: {shape} error {e.status} {e.code}: {e.message}")
            time.sleep(60)  # launch API is rate-limited; space out shapes
        time.sleep(RETRY_SECONDS)


def finish(instance_id):
    log("Waiting for RUNNING...")
    oci.wait_until(compute, compute.get_instance(instance_id), "lifecycle_state", "RUNNING", max_wait_seconds=900)
    ip = None
    for _ in range(20):
        ip = public_ip(instance_id)
        if ip:
            break
        time.sleep(10)
    log(f"RUNNING. Public IP: {ip}")
    log(f"SSH: ssh -i ~/.ssh/oracle_kite ubuntu@{ip}")


if __name__ == "__main__":
    main()
