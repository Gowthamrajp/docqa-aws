"""The database for an AWS account on the Free plan, which refuses the cluster that infra/lib/database.ts makes.

The Free plan allows only Aurora's "express configuration", and CloudFormation has no setting for it. So this script
makes the cluster, and CDK makes everything else (DECISIONS.md, entry 32). Run it signed in to that account, in its
region:

python -m scripts.express_db create [stage]   before "cdk deploy -c database=express": the cluster
python -m scripts.express_db login [stage]    after it: the app's own login, with the password CDK made
python -m scripts.express_db delete [stage]   after "cdk destroy": the cluster and everything in it
"""

import json
import sys
import time
from typing import Any

from app.settings import Settings

ADMIN = "postgres"  # express clusters come with this user. It has no password, only short-lived IAM tokens.
WAIT_SECONDS = 900
POLL_SECONDS = 10


def cluster_id(stage: str) -> str:
    return f"docqa-{stage}-express"  # infra/lib/express-database.ts builds the cluster's ARN from the same name


def create(rds: Any, stage: str) -> dict[str, Any]:
    name = cluster_id(stage)
    try:
        rds.create_db_cluster(
            DBClusterIdentifier=name,
            Engine="aurora-postgresql",
            WithExpressConfiguration=True,
            # The same limits as infra/lib/database.ts: asleep when idle, and never more than 2 units.
            ServerlessV2ScalingConfiguration={"MinCapacity": 0, "MaxCapacity": 2, "SecondsUntilAutoPause": 300},
            Tags=[{"Key": "project", "Value": "docqa"}, {"Key": "stage", "Value": stage}],
        )
    except rds.exceptions.DBClusterAlreadyExistsFault:
        print(f"{name} is already there")
    cluster = wait_until_ready(rds, name)
    if not cluster.get("HttpEndpointEnabled"):
        rds.enable_http_endpoint(ResourceArn=cluster["DBClusterArn"])  # the Data API, which is all the app uses
        cluster = wait_until_ready(rds, name)
    return cluster


def wait_until_ready(rds: Any, name: str) -> dict[str, Any]:
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        cluster = rds.describe_db_clusters(DBClusterIdentifier=name)["DBClusters"][0]
        members = rds.describe_db_instances(Filters=[{"Name": "db-cluster-id", "Values": [name]}])["DBInstances"]
        states = [cluster["Status"], *(m["DBInstanceStatus"] for m in members)]
        if members and all(state == "available" for state in states):
            return cluster
        if time.monotonic() >= deadline:
            raise SystemExit(f"{name} is still not ready: {', '.join(states)}")
        time.sleep(POLL_SECONDS)


def add_login(admin: Any, admin_docqa: Any, user: str, password: str) -> None:
    """Give the app its own user and database. It owns that database and nothing else; it isn't the admin.

    admin and admin_docqa are connections to the databases "postgres" and "docqa"; the second is a function, because the
    database may not exist yet.
    """
    from psycopg import sql

    # Hashed here, so the password itself is never in a statement that the server could log.
    hashed = admin.pgconn.encrypt_password(password.encode(), user.encode(), b"scram-sha-256").decode()
    exists = admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [user]).fetchone()
    verb = sql.SQL("ALTER" if exists else "CREATE")
    admin.execute(sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(verb, sql.Identifier(user), sql.Literal(hashed)))
    if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", [Settings.db_name]).fetchone():
        # The admin may only hand a database to a role that it is a member of.
        admin.execute(sql.SQL("GRANT {} TO CURRENT_USER").format(sql.Identifier(user)))
        admin.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(Settings.db_name), sql.Identifier(user))
        )
    with admin_docqa() as docqa:
        docqa.execute("CREATE EXTENSION IF NOT EXISTS vector")  # needs the admin; the migration then finds it there


def connect_as_admin(rds: Any, cluster: dict[str, Any], database: str) -> Any:
    import certifi
    import psycopg

    host, port = cluster["Endpoint"], cluster["Port"]
    return psycopg.connect(
        host=host,
        port=port,
        dbname=database,
        user=ADMIN,
        password=rds.generate_db_auth_token(DBHostname=host, Port=port, DBUsername=ADMIN),  # lasts 15 minutes
        sslmode="verify-full",
        sslrootcert=certifi.where(),
        connect_timeout=60,  # it may be asleep
        autocommit=True,  # CREATE DATABASE can't run inside a transaction
    )


def delete(rds: Any, stage: str) -> None:
    name = cluster_id(stage)
    for member in rds.describe_db_instances(Filters=[{"Name": "db-cluster-id", "Values": [name]}])["DBInstances"]:
        rds.delete_db_instance(DBInstanceIdentifier=member["DBInstanceIdentifier"], SkipFinalSnapshot=True)
    rds.delete_db_cluster(DBClusterIdentifier=name, SkipFinalSnapshot=True)


def main() -> None:
    import boto3

    command = sys.argv[1] if len(sys.argv) > 1 else ""
    stage = sys.argv[2] if len(sys.argv) > 2 else "dev"
    rds = boto3.client("rds")
    if command == "create":
        cluster = create(rds, stage)
        print(f"ready: {cluster_id(stage)}, PostgreSQL {cluster['EngineVersion']}")
    elif command == "login":
        stack = boto3.client("cloudformation").describe_stacks(StackName=f"docqa-{stage}")["Stacks"][0]
        secret_arn = next(o["OutputValue"] for o in stack["Outputs"] if o["OutputKey"] == "DbSecretArn")
        secret = json.loads(boto3.client("secretsmanager").get_secret_value(SecretId=secret_arn)["SecretString"])
        cluster = wait_until_ready(rds, cluster_id(stage))
        with connect_as_admin(rds, cluster, "postgres") as admin:
            add_login(
                admin,
                lambda: connect_as_admin(rds, cluster, Settings.db_name),
                secret["username"],
                secret["password"],
            )
        print(f"{secret['username']} can sign in to the database {Settings.db_name}")
    elif command == "delete":
        delete(rds, stage)
        print(f"deleting {cluster_id(stage)}")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
