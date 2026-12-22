/-
  Gate.lean - a Lean 4 proof of the verification gate's core safety rule.

  A PASS receipt is bound to the exact revision (repo, commit SHA, tracked-tree
  hash) it checked. FAILs are keyed by (repo, SHA) in a list that only grows, so
  a FAIL can never be overwritten by a later FAIL for another SHA. A change lands
  only with a matching PASS and no FAIL for its own (repo, SHA).

  No `sorry`, no custom axioms: Lean core only.
-/
namespace Gate

/-- The gate's view of one change. `passRepo`/`passSha`/`passTree` are the
    revision a PASS was recorded for (`none` = no PASS); `failed` is the
    append-only list of (repo, SHA) pairs that carry a FAIL; `merged` is the
    landing latch. -/
structure State where
  repo : Nat
  headSha : Nat
  headTree : Nat
  passRepo : Option Nat
  passSha : Option Nat
  passTree : Option Nat
  failed : List (Nat × Nat)
  merged : Bool
  deriving DecidableEq, Repr

/-- A PASS counts only on an exact repo, SHA and tree-hash match. -/
def ReceiptMatches (s : State) : Prop :=
  s.passRepo = some s.repo ∧ s.passSha = some s.headSha ∧ s.passTree = some s.headTree

/-- A FAIL bound to this change's (repo, SHA) blocks it. -/
def FailedAt (s : State) : Prop :=
  (s.repo, s.headSha) ∈ s.failed

/-- The gate's core safety rule: any merged state has a matching PASS and no
    FAIL for its (repo, SHA). -/
def Safe (s : State) : Prop :=
  s.merged = true → ReceiptMatches s ∧ ¬ FailedAt s

/-- The initial state: nothing verified, nothing failed, not merged. -/
def initial : State where
  repo := 0
  headSha := 0
  headTree := 0
  passRepo := none
  passSha := none
  passTree := none
  failed := []
  merged := false

/-- One honest gate step. `verifyFail` APPENDS to the FAIL list (a FAIL can never
    be overwritten); `merge` requires a matching PASS and no FAIL at the head.
    `verify` may re-run and simply refreshes the matching receipt. -/
inductive Step : State → State → Prop where
  | verify (s : State) :
      Step s { s with passRepo := some s.repo, passSha := some s.headSha, passTree := some s.headTree }
  | verifyFail (s : State) (h : s.merged = false) :
      Step s { s with failed := (s.repo, s.headSha) :: s.failed }
  | edit (s : State) (sha tree : Nat) (h : s.merged = false) :
      Step s { s with headSha := sha, headTree := tree }
  | merge (s : State) (hr : ReceiptMatches s) (hf : ¬ FailedAt s) :
      Step s { s with merged := true }

/-- A state that is not yet merged satisfies the safety rule vacuously. -/
theorem safe_of_not_merged (s : State) (h : s.merged = false) : Safe s := by
  intro hm
  rw [h] at hm
  cases hm

/-- A merge can only happen with a matching PASS and no FAIL, so the state it
    produces is safe. -/
theorem merge_safe (s : State) (hr : ReceiptMatches s) (hf : ¬ FailedAt s) :
    Safe { s with merged := true } := by
  intro _
  exact ⟨hr, hf⟩

/-- Re-verifying refreshes the PASS to the current revision, so it preserves
    safety: the new receipt matches, and the FAIL list is unchanged. -/
theorem verify_safe {s : State} (hs : Safe s) :
    Safe { s with passRepo := some s.repo, passSha := some s.headSha, passTree := some s.headTree } := by
  intro hm
  have hm' : s.merged = true := by simpa using hm
  rcases hs hm' with ⟨_, hf⟩
  exact ⟨⟨rfl, rfl, rfl⟩, hf⟩

/-- A FAIL is never forgotten: every recorded (repo, SHA) stays recorded. -/
theorem fail_monotone {s s' : State} (h : Step s s') :
    ∀ x, x ∈ s.failed → x ∈ s'.failed := by
  cases h with
  | verify => intro x hx; exact hx
  | verifyFail hg => intro x hx; exact List.Mem.tail _ hx
  | edit sha tree hg => intro x hx; exact hx
  | merge hr hf => intro x hx; exact hx

/-- The safety rule is preserved by every honest step. The hypothesis `hs` is
    used to carry safety across `verify`. -/
theorem safe_preserved {s s' : State} (h : Step s s') (hs : Safe s) : Safe s' := by
  cases h with
  | verify => exact verify_safe hs
  | verifyFail hg => exact safe_of_not_merged _ (by simpa using hg)
  | edit sha tree hg => exact safe_of_not_merged _ (by simpa using hg)
  | merge hr hf => exact merge_safe _ hr hf

/-- The initial state is safe. -/
theorem initial_safe : Safe initial := safe_of_not_merged initial rfl

/-- Reachability in finitely many honest steps. -/
inductive Reach : State → State → Prop where
  | refl (s : State) : Reach s s
  | step {a b c : State} (hab : Reach a b) (hbc : Step b c) : Reach a c

/-- Every state reachable from the initial state is safe. -/
theorem reachable_safe {s : State} (h : Reach initial s) : Safe s := by
  induction h with
  | refl => exact initial_safe
  | step hab hbc ih => exact safe_preserved hbc ih

/-- The headline rule: a reachable merged change has a matching PASS for the
    exact current (repo, SHA, tree). -/
theorem merged_implies_matching_pass {s : State} (h : Reach initial s) :
    s.merged = true → ReceiptMatches s :=
  fun hm => (reachable_safe h hm).1

/-- The headline rule, FAIL half: a reachable merged change has no FAIL for its
    own (repo, SHA). -/
theorem merged_implies_no_fail {s : State} (h : Reach initial s) :
    s.merged = true → ¬ FailedAt s :=
  fun hm => (reachable_safe h hm).2

/-- FAILs are never forgotten along any finite path, so the unsafe replay
    (fail SHA 0, overwrite with SHA 1, edit back to SHA 0, merge) cannot reach a
    safe merged state. -/
theorem fail_never_forgotten {s s' : State} (h : Reach s s') :
    ∀ x, x ∈ s.failed → x ∈ s'.failed := by
  induction h with
  | refl => intro x hx; exact hx
  | step hab hbc ih => intro x hx; exact fail_monotone hbc x (ih x hx)

/-- The reported replay is blocked: after failing (repo, 0), failing (repo, 1)
    and editing back to SHA 0, the FAIL for (repo, 0) is still recorded, so no
    merge guard (which needs `¬ FailedAt`) can hold. -/
theorem sre_replay_blocked :
    ¬ (¬ FailedAt { initial with headSha := 0, headTree := 0, failed := [(0, 1), (0, 0)] }) := by
  simp [FailedAt, initial]

end Gate
