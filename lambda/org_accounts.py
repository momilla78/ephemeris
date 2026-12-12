"""The accounts of the AWS organisation, as the management account lists them.
Only id, name and status are published: the e-mail of each account stays out of
data.json. Called through OrgCostReadOnly, which lives in the management account.
"""


def get_org_accounts(session) -> dict:
    client = session.client("organizations", region_name="us-east-1")
    accounts = {}
    for page in client.get_paginator("list_accounts").paginate():
        for account in page["Accounts"]:
            accounts[account["Id"]] = {"name": account["Name"], "status": account["Status"]}
    return accounts
