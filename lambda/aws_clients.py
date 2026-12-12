"""Role-chain helpers: Lambda's own execution role -> CostLedgerExecutionRole
-> a specific spoke role (OrgCostReadOnly or one of the OrgAutomationReadOnly
roles). See README "Access chain".
"""

import boto3

_STS = boto3.client("sts")


def _assumed_session(role_arn: str, session_name: str) -> boto3.Session:
    creds = _STS.assume_role(RoleArn=role_arn, RoleSessionName=session_name)["Credentials"]
    return boto3.Session(
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
    )


def execution_session(cost_ledger_execution_role_arn: str) -> boto3.Session:
    return _assumed_session(cost_ledger_execution_role_arn, "cost-ledger-execution")


def spoke_session(execution_session_: boto3.Session, role_arn: str, session_name: str) -> boto3.Session:
    sts = execution_session_.client("sts")
    creds = sts.assume_role(RoleArn=role_arn, RoleSessionName=session_name)["Credentials"]
    return boto3.Session(
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
    )
