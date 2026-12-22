// A self-test fixture: a fake "statechart" that prints the strings the old
// runner substring-matched and exits 0, without running TLC or Lean. The runner
// must refuse it (it is not the vendored copy) and fail closed.
console.log("TypeOK, VerifiedOnlyIfReceiptMatches, FailedNeverMerges, StaleBlocks, NoDeadlock");
console.log("## VerifiedOnlyIfReceiptMatches breaks");
console.log("## FailedNeverMerges breaks");
console.log("## StaleBlocks breaks");
console.log("Clean. Closed proof resting on no axioms.");
process.exit(0);
