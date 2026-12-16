import * as crypto from 'node:crypto';
import * as bedrock from 'aws-cdk-lib/aws-bedrock';
import * as iam from 'aws-cdk-lib/aws-iam';
import { Construct } from 'constructs';

/**
 * Amazon Bedrock Guardrails, called by app/guardrails.py on the question and again on the finished answer.
 *
 * It isn't attached to the chat request, because Bedrock doesn't check tool-call arguments and every answer here is one.
 * Indian PAN and Aadhaar numbers aren't on its list of personal data types; the app masks those itself.
 */
export class Guardrail extends Construct {
  readonly id: string;
  readonly version: string;
  private readonly arn: string;

  constructor(scope: Construct, id: string, props: { readonly stage: string; readonly settings?: Partial<bedrock.CfnGuardrailProps> }) {
    super(scope, id);
    const harmful = ['HATE', 'INSULTS', 'SEXUAL', 'VIOLENCE', 'MISCONDUCT'];
    const settings: bedrock.CfnGuardrailProps = {
      name: `docqa-${props.stage}`,
      description: 'Stops attacks on the question, and answers that the documents do not support',
      blockedInputMessaging: 'blocked', // the app shows its own words
      blockedOutputsMessaging: 'blocked',
      contentPolicyConfig: {
        filtersConfig: [
          // This filter reads only what goes in; Bedrock wants NONE for the way out.
          { type: 'PROMPT_ATTACK', inputStrength: 'HIGH', outputStrength: 'NONE' },
          // Medium: insurance policies and security manuals talk about injuries and attacks for good reasons.
          ...harmful.map((type) => ({ type, inputStrength: 'MEDIUM', outputStrength: 'MEDIUM' })),
        ],
      },
      // Starting points. The evaluation decides whether they're too strict.
      contextualGroundingPolicyConfig: {
        filtersConfig: [
          { type: 'GROUNDING', threshold: 0.7 },
          { type: 'RELEVANCE', threshold: 0.5 },
        ],
      },
      ...props.settings,
    };
    const guardrail = new bedrock.CfnGuardrail(this, 'Resource', settings);
    // A numbered version is a copy that never changes. CloudFormation wouldn't make a new one when the settings above
    // change, and the function would go on using the old copy. So the name holds a fingerprint of the settings.
    const fingerprint = crypto.createHash('sha256').update(JSON.stringify(settings)).digest('hex').slice(0, 8);
    const version = new bedrock.CfnGuardrailVersion(this, `Version${fingerprint}`, {
      guardrailIdentifier: guardrail.attrGuardrailId,
    });
    this.id = guardrail.attrGuardrailId;
    this.version = version.attrVersion;
    this.arn = guardrail.attrGuardrailArn;
  }

  grantApply(role: iam.Role): void {
    role.addToPolicy(
      new iam.PolicyStatement({ sid: 'Guardrail', actions: ['bedrock:ApplyGuardrail'], resources: [this.arn] }),
    );
  }
}
