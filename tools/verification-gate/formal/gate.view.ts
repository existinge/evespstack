// Plain-English view for the gate specs (honest and broken).
// Only the exports the statechart command reads: title, state, step.

export const title = "Verification gate: a verdict counts only for the exact revision it checked";

type Vars = {
  head_sha: number;
  head_tree: number;
  stage: string;
  receipt_sha: number;
  receipt_tree: number;
  failed_shas: number[];
  merged: boolean;
};

const receiptMatches = (v: Vars): boolean =>
  v.receipt_sha === v.head_sha && v.receipt_tree === v.head_tree;

// failed_shas is a TLA+ set, projected to a JSON array (append-only).
const failedAtHead = (v: Vars): boolean => v.failed_shas.includes(v.head_sha);

export const state = (v: Vars): string => {
  const stale = v.stage === "verified" && !receiptMatches(v);
  if (v.merged) {
    if (!receiptMatches(v)) return "Landed on a stale or mismatched PASS";
    if (failedAtHead(v)) return "Landed despite a FAIL";
    return "Landed";
  }
  if (stale)
    return failedAtHead(v) ? "Verified, stale, FAIL blocking" : "Verified, stale";
  if (v.stage === "verified")
    return failedAtHead(v) ? "Verified, FAIL blocking" : "Verified";
  return failedAtHead(v) ? "Draft, failed" : "Draft";
};

export const step = (action: string, from: Vars): string | null => {
  if (action === "Verify") return "verification passes";
  if (action === "VerifyFail") return "verification fails";
  if (action === "Edit")
    return from.stage === "verified"
      ? "the change is edited after verification"
      : "the change is edited";
  if (action === "EditSha")
    return from.stage === "verified"
      ? "the commit SHA moves after verification"
      : "the commit SHA moves";
  if (action === "EditTree")
    return from.stage === "verified"
      ? "the tree hash changes after verification"
      : "the tree hash changes";
  if (action === "Corrupt") return "the head is moved outside the valid range";
  if (action === "Merge") {
    if (from.stage !== "verified") return "merge without a verified stage";
    if (!receiptMatches(from)) return "merge on a stale or mismatched PASS";
    if (failedAtHead(from)) return "merge despite a FAIL at this SHA";
    return "merge the verified change";
  }
  return null; // Done is a self-loop inside the landed state.
};
