import type { VerificationKind } from "../types";

interface TagSpec {
  text: string;
  tone: "ran" | "judged" | "self";
  hint: string;
}

const SPECS: Record<string, TagSpec> = {
  verified_execution: { text: "ran", tone: "ran", hint: "Code was executed in the isolated runner" },
  real_library_execution: { text: "ran", tone: "ran", hint: "Real library code was executed" },
  simulated_environment: { text: "simulated", tone: "judged", hint: "Run in a simulated environment" },
  rubric_only: { text: "rubric", tone: "judged", hint: "Graded against a rubric, not executed" },
  model_judgment: { text: "model-judged", tone: "judged", hint: "Judged by a model, not executed" },
  learner_self_attestation: { text: "self-reported", tone: "self", hint: "Reported by the learner, unverified" },
  manual_unverified: { text: "self-reported", tone: "self", hint: "Entered manually, unverified" },
};

/** Trust-ordered evidence source. Shown only where the source changes how much to believe a claim. */
export function EvidenceTag({ kind }: { kind: VerificationKind | string | null | undefined }) {
  if (!kind) return null;
  const spec = SPECS[kind] ?? { text: kind.replace(/_/g, " "), tone: "judged", hint: kind };
  return (
    <span className={`evidence-tag evidence-tag--${spec.tone}`} title={spec.hint}>
      {spec.text}
    </span>
  );
}
