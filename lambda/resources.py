"""Full resource inventory per project account (including free resources),
via the Resource Groups Tagging API through each account's
OrgAutomationReadOnly role. Only sees tagged resources — everything created
via Terraform in this org is tagged (Project/Environment/Owner/ManagedBy),
so this is a reasonable proxy for "what a project is using", not a
guarantee of completeness for anything created by hand without tags.
"""


def _resource_type(arn: str) -> str:
    parts = arn.split(":", 5)
    if len(parts) < 6:
        return arn
    service = parts[2]
    resource_part = parts[5]
    resource_type = resource_part.split("/")[0].split(":")[0]
    return f"{service}:{resource_type}"


def get_resources(session, region: str) -> list[dict]:
    client = session.client("resourcegroupstaggingapi", region_name=region)
    paginator = client.get_paginator("get_resources")
    resources = []
    for page in paginator.paginate():
        for item in page["ResourceTagMappingList"]:
            arn = item["ResourceARN"]
            resources.append(
                {
                    "arn": arn,
                    "type": _resource_type(arn),
                    "tags": {t["Key"]: t["Value"] for t in item.get("Tags", [])},
                }
            )
    resources.sort(key=lambda r: (r["type"], r["arn"]))
    return resources
