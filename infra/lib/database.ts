import * as cdk from 'aws-cdk-lib/core';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as rds from 'aws-cdk-lib/aws-rds';
import { Construct } from 'constructs';

/** What the stack needs from a database. There are two kinds: the one below, and the one in express-database.ts. */
export interface AppDatabase {
  readonly clusterArn: string;
  /** The secret holding the app's database login. */
  readonly secretArn: string;
  /** SQL on this cluster, and reading its secret. */
  grantDataApiAccess(role: iam.Role): void;
}

export interface DatabaseProps {
  /** True protects the cluster and leaves a snapshot when the stack is deleted. False deletes everything with it. */
  readonly keepData: boolean;
}

/**
 * Aurora PostgreSQL Serverless v2 with pgvector, reached only through the RDS Data API (HTTPS, IAM and a secret).
 * Nothing connects to it over the network, so the VPC has no internet route, no NAT gateway and no open port.
 */
export class Database extends Construct implements AppDatabase {
  static readonly NAME = 'docqa';
  private readonly cluster: rds.DatabaseCluster;

  constructor(scope: Construct, id: string, { keepData }: DatabaseProps) {
    super(scope, id);

    // Aurora has to live in a VPC, in subnets of at least two Availability Zones.
    const vpc = new ec2.Vpc(this, 'Vpc', {
      ipAddresses: ec2.IpAddresses.cidr('10.0.0.0/24'),
      maxAzs: 2,
      natGateways: 0,
      subnetConfiguration: [{ name: 'database', subnetType: ec2.SubnetType.PRIVATE_ISOLATED, cidrMask: 27 }],
    });
    cdk.Validations.of(vpc).acknowledge({
      id: 'AwsSolutions-VPC7',
      reason: 'Flow logs would have nothing to show: only Aurora is in this VPC, with no internet route and no open port.',
    });

    const securityGroup = new ec2.SecurityGroup(this, 'SecurityGroup', {
      vpc,
      description: 'docqa Aurora: nothing may connect; the Data API does not use the network path',
      allowAllOutbound: false,
    });

    this.cluster = new rds.DatabaseCluster(this, 'Cluster', {
      // 17.7 is a long-term support version. Filtered vector search needs pgvector 0.8, which 17.4 and later have.
      engine: rds.DatabaseClusterEngine.auroraPostgres({ version: rds.AuroraPostgresEngineVersion.VER_17_7 }),
      writer: rds.ClusterInstance.serverlessV2('Writer', { publiclyAccessible: false }),
      serverlessV2MinCapacity: 0, // pauses when idle, and then only storage is billed
      serverlessV2MaxCapacity: 2, // the cost ceiling: 2 ACU, about 4 GB of memory
      serverlessV2AutoPauseDuration: cdk.Duration.minutes(5), // the shortest allowed
      vpc,
      vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_ISOLATED },
      securityGroups: [securityGroup],
      defaultDatabaseName: Database.NAME,
      enableDataApi: true,
      credentials: rds.Credentials.fromUsername('docqa_admin'),
      manageMasterUserPassword: true, // RDS makes the password, keeps it in Secrets Manager and rotates it weekly
      iamAuthentication: true,
      storageEncrypted: true,
      deletionProtection: keepData,
      removalPolicy: keepData ? cdk.RemovalPolicy.SNAPSHOT : cdk.RemovalPolicy.DESTROY,
    });
    cdk.Validations.of(this.cluster).acknowledge({
      id: 'AwsSolutions-RDS11',
      reason: 'A different port would hide nothing: no security group rule lets anything reach this one.',
    });
    if (!keepData) {
      cdk.Validations.of(this.cluster).acknowledge({
        id: 'AwsSolutions-RDS10',
        reason: 'A dev stack must be easy to delete, and its data comes back by ingesting the same PDFs again.',
      });
    }
  }

  get clusterArn(): string {
    return this.cluster.clusterArn;
  }

  get secretArn(): string {
    return this.cluster.secret!.secretArn; // made by RDS
  }

  grantDataApiAccess(role: iam.Role): void {
    this.cluster.grantDataApiAccess(role);
  }
}
