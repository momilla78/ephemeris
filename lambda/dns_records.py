"""DNS facts per project account: public hosted zones with their NS records.
Judging which delegations dangle needs every account's answer side by side, so
that is done by the Ephemeris collector, not here. Route 53 is a global
service: any region works for the endpoint.
"""


def get_dns(session) -> dict:
    route53 = session.client("route53", region_name="us-east-1")

    zones = []
    for page in route53.get_paginator("list_hosted_zones").paginate():
        for zone in page["HostedZones"]:
            if zone["Config"].get("PrivateZone"):
                continue
            records = []
            paginator = route53.get_paginator("list_resource_record_sets")
            for rr_page in paginator.paginate(HostedZoneId=zone["Id"]):
                for rec in rr_page["ResourceRecordSets"]:
                    if rec["Type"] == "NS":
                        records.append({"name": rec["Name"],
                                        "values": [v["Value"] for v in rec["ResourceRecords"]]})
            zones.append({"name": zone["Name"], "records": records})

    return {"zones": zones}
