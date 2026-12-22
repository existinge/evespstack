--------------------------- MODULE gate ---------------------------
(***************************************************************************)
(* The verification gate's real rule, modelled.                            *)
(*                                                                         *)
(* A verification verdict (a receipt) is bound to the exact commit SHA and *)
(* to the tracked-tree hash it inspected. A change may land only when a    *)
(* PASS receipt matches the head SHA AND the head tree hash, and no FAIL   *)
(* receipt is bound to the head SHA. Editing or adding a commit moves the  *)
(* head, which makes any earlier PASS stale until the change is re-        *)
(* verified.                                                               *)
(*                                                                         *)
(* Discipline (from the Pilot 1 audit): receipt_sha and receipt_tree are   *)
(* written only by Verify; failed_shas is written only by VerifyFail and is *)
(* APPEND-ONLY (a FAIL is never forgotten); the merged latch is written     *)
(* only by Merge. A broken variant therefore differs only in the guard      *)
(* Merge drops. The set (not a scalar) is what stops a SHA that already     *)
(* failed from being merged after a non-monotonic EditSha moves back to it. *)
(***************************************************************************)
EXTENDS Naturals

Shas  == 1..2
Trees == 1..2
NoVal == 0

VARIABLES
    head_sha,      \* the current commit SHA of the change
    head_tree,     \* the tracked-tree hash of the current head
    stage,         \* "draft" or "verified": the workflow's own label
    receipt_sha,   \* the SHA the current PASS receipt is bound to (NoVal = none)
    receipt_tree,  \* the tree hash the PASS receipt is bound to (NoVal = none)
    failed_shas,   \* the set of SHAs a FAIL receipt is bound to; append-only
    merged         \* latch: this change has landed

vars == <<head_sha, head_tree, stage, receipt_sha, receipt_tree, failed_shas, merged>>

Init ==
    /\ head_sha = 1
    /\ head_tree = 1
    /\ stage = "draft"
    /\ receipt_sha = NoVal
    /\ receipt_tree = NoVal
    /\ failed_shas = {}
    /\ merged = FALSE

(* A PASS for the current head: record a receipt bound to the exact SHA and *)
(* tree hash that were checked. Re-running it re-verifies the head.        *)
Verify ==
    /\ merged = FALSE
    /\ stage' = "verified"
    /\ receipt_sha' = head_sha
    /\ receipt_tree' = head_tree
    /\ UNCHANGED <<head_sha, head_tree, failed_shas, merged>>

(* A FAIL for the current head: add that SHA to the set. It is append-only,  *)
(* so it stays and blocks that (repo, SHA) forever. The PASS receipt, if     *)
(* any, is left in place so the FAIL must win over it.                       *)
VerifyFail ==
    /\ merged = FALSE
    /\ stage' = "draft"
    /\ failed_shas' = failed_shas \cup {head_sha}
    /\ UNCHANGED <<head_sha, head_tree, receipt_sha, receipt_tree, merged>>

(* The change is edited or a new commit lands. The head moves, so any PASS  *)
(* already recorded no longer describes the code: it is now stale.         *)
Edit ==
    /\ merged = FALSE
    /\ head_sha' = head_sha + 1
    /\ head_sha' \in Shas
    /\ head_tree' = head_tree + 1
    /\ head_tree' \in Trees
    /\ UNCHANGED <<stage, receipt_sha, receipt_tree, failed_shas, merged>>

(* The tracked tree moves without the commit SHA, so a PASS whose SHA still   *)
(* matches has a tree hash that does not: a tree-staleness.                  *)
EditTree ==
    /\ merged = FALSE
    /\ head_tree' \in Trees
    /\ head_tree' /= head_tree
    /\ UNCHANGED <<head_sha, stage, receipt_sha, receipt_tree, failed_shas, merged>>

(* The commit SHA moves without the tracked tree, so a PASS whose tree hash   *)
(* still matches has a SHA that does not: a SHA-staleness. Because it is not  *)
(* monotone, the same SHA can be revisited; the append-only failed_shas set   *)
(* is what keeps a re-visited failed SHA blocked.                             *)
EditSha ==
    /\ merged = FALSE
    /\ head_sha' \in Shas
    /\ head_sha' /= head_sha
    /\ UNCHANGED <<head_tree, stage, receipt_sha, receipt_tree, failed_shas, merged>>

(* Merge. A PASS counts only on an exact SHA and tree-hash match, and a     *)
(* FAIL bound to the head SHA (anywhere in the set) blocks.                *)
Merge ==
    /\ merged = FALSE
    /\ stage = "verified"
    /\ receipt_sha = head_sha
    /\ receipt_tree = head_tree
    /\ head_sha \notin failed_shas
    /\ merged' = TRUE
    /\ UNCHANGED <<head_sha, head_tree, stage, receipt_sha, receipt_tree, failed_shas>>

(* Absorbing end state, so no run deadlocks. *)
Done ==
    /\ merged = TRUE
    /\ UNCHANGED vars

Next == Verify \/ VerifyFail \/ Edit \/ EditSha \/ EditTree \/ Merge \/ Done

Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ head_sha \in Shas
    /\ head_tree \in Trees
    /\ stage \in {"draft", "verified"}
    /\ receipt_sha \in ({NoVal} \cup Shas)
    /\ receipt_tree \in ({NoVal} \cup Trees)
    /\ failed_shas \subseteq Shas
    /\ merged \in BOOLEAN

(* The workflow's label is "verified" but the PASS it carries no longer      *)
(* describes the head. The gate must not land while stale.                 *)
stale ==
    /\ stage = "verified"
    /\ (receipt_sha /= head_sha \/ receipt_tree /= head_tree)

(* Rule 1: nothing is Merged unless the PASS receipt matches the exact head *)
(* SHA and tree hash.                                                      *)
VerifiedOnlyIfReceiptMatches ==
    merged = TRUE => (receipt_sha = head_sha /\ receipt_tree = head_tree)

(* Rule 2: a FAIL bound to the head SHA can never be merged.               *)
FailedNeverMerges ==
    merged = TRUE => head_sha \notin failed_shas

(* Rule 3: a stale PASS blocks; the change must be re-verified first.      *)
StaleBlocks ==
    stale => merged = FALSE

=============================================================================
