import * as cdk from 'aws-cdk-lib/core';
import * as iam from 'aws-cdk-lib/aws-iam';

/** The models the API may call. app/settings.py has the same defaults, and a test keeps the two in step. */
export const CHAT_MODEL_ID = 'global.anthropic.claude-haiku-5-5';
export const EMBEDDING_MODEL_ID = 'amazon.titan-embed-text-v2:0';
/** Marks the answers in the evaluation (eval/judge.py). Only the pipeline may call it, never the API. */
export const JUDGE_MODEL_ID = 'global.anthropic.claude-sonnet-5-5';

/**
 * Lets a role call these chat models and the embedding model, and nothing else on Bedrock.
 *
 * "global." is an inference profile: Bedrock runs the request in whichever region has room. AWS asks for three
 * permissions for that: the profile, the model in this region, and the model in no particular region. The last two count
 * only when the call came through the profile.
 * https://docs.aws.amazon.com/bedrock/latest/userguide/global-cross-region-inference.html
 */
export function grantModels(role: iam.Role, chatModelIds: string[] = [CHAT_MODEL_ID]): void {
  const { partition, region, account } = cdk.Stack.of(role);

  const allow = (sid: string, resource: string, conditions?: Record<string, string>) =>
    role.addToPolicy(
      new iam.PolicyStatement({
        sid,
        actions: ['bedrock:InvokeModel'], // also covers the Converse API
        resources: [resource],
        conditions: conditions && { StringEquals: conditions },
      }),
    );

  chatModelIds.forEach((id, i) => {
    const n = i || ''; // statement names must differ within a role
    const model = id.replace(/^global\./, '');
    const profileArn = `arn:${partition}:bedrock:${region}:${account}:inference-profile/${id}`;
    allow(`ChatProfile${n}`, profileArn, { 'aws:RequestedRegion': region });
    allow(`ChatModelInThisRegion${n}`, `arn:${partition}:bedrock:${region}::foundation-model/${model}`, {
      'aws:RequestedRegion': region,
      'bedrock:InferenceProfileArn': profileArn,
    });
    allow(`ChatModelInAnyRegion${n}`, `arn:${partition}:bedrock:::foundation-model/${model}`, {
      'aws:RequestedRegion': 'unspecified',
      'bedrock:InferenceProfileArn': profileArn,
    });
  });
  allow('Embeddings', `arn:${partition}:bedrock:${region}::foundation-model/${EMBEDDING_MODEL_ID}`);
}
