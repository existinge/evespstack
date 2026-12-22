--------------------------- MODULE gate_broken ---------------------------
(***************************************************************************)
(* The SAME gate model with the checks removed from Merge:                 *)
(*                                                                         *)
(*   /\ stage = "verified"                 (a verified workflow label)     *)
(*   /\ receipt_sha = head_sha             (the binding guard)             *)
(*   /\ receipt_tree = head_tree           (the binding guard)             *)
(*   /\ head_sha \notin failed_shas        (the FAIL guard)                *)
(*                                                                         *)
(* Merge is left with no check at all, so TLC finds the shortest bug path  *)
(* to each broken rule: VerifiedOnlyIfReceiptMatches, StaleBlocks and      *)
(* FailedNeverMerges. Every other action is identical to gate.tla, so each *)
(* bug is caused only by the dropped guards.                               *)
(***************************************************************************)
EXTENDS Naturals

Shas  == 1..2
Trees == 1..2
NoVal == 0

VARIABLES
    head_sha,
    head_tree,
    stage,
    receipt_sha,
    receipt_tree,
    failed_shas,
    merged

vars == <<head_sha, head_tree, stage, receipt_sha, receipt_tree, failed_shas, merged>>

Init ==
    /\ head_sha = 1
    /\ head_tree = 1
    /\ stage = "draft"
    /\ receipt_sha = NoVal
    /\ receipt_tree = NoVal
    /\ failed_shas = {}
    /\ merged = FALSE

Verify ==
    /\ merged = FALSE
    /\ stage' = "verified"
    /\ receipt_sha' = head_sha
    /\ receipt_tree' = head_tree
    /\ UNCHANGED <<head_sha, head_tree, failed_shas, merged>>

VerifyFail ==
    /\ merged = FALSE
    /\ stage' = "draft"
    /\ failed_shas' = failed_shas \cup {head_sha}
    /\ UNCHANGED <<head_sha, head_tree, receipt_sha, receipt_tree, merged>>

Edit ==
    /\ merged = FALSE
    /\ head_sha' = head_sha + 1
    /\ head_sha' \in Shas
    /\ head_tree' = head_tree + 1
    /\ head_tree' \in Trees
    /\ UNCHANGED <<stage, receipt_sha, receipt_tree, failed_shas, merged>>

EditTree ==
    /\ merged = FALSE
    /\ head_tree' \in Trees
    /\ head_tree' /= head_tree
    /\ UNCHANGED <<head_sha, stage, receipt_sha, receipt_tree, failed_shas, merged>>

EditSha ==
    /\ merged = FALSE
    /\ head_sha' \in Shas
    /\ head_sha' /= head_sha
    /\ UNCHANGED <<head_tree, stage, receipt_sha, receipt_tree, failed_shas, merged>>

(* The guards are removed: this is the bug. *)
Merge ==
    /\ merged = FALSE
    /\ merged' = TRUE
    /\ UNCHANGED <<head_sha, head_tree, stage, receipt_sha, receipt_tree, failed_shas>>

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

stale ==
    /\ stage = "verified"
    /\ (receipt_sha /= head_sha \/ receipt_tree /= head_tree)

VerifiedOnlyIfReceiptMatches ==
    merged = TRUE => (receipt_sha = head_sha /\ receipt_tree = head_tree)

FailedNeverMerges ==
    merged = TRUE => head_sha \notin failed_shas

StaleBlocks ==
    stale => merged = FALSE

=============================================================================
