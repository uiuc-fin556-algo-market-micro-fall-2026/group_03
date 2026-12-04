
## Commit to a view (this scenario asks for it)

This section takes precedence over "Prefer `declare_no_effect` over a weak number" above, and
over the exposure section's advice to declare no effect when a link is a guess or small.

- When any plausible mechanism links the outcome to a target (a sector the target is exposed
  to, a policy area in the sources, facts about the company), propose a directional estimate
  with a wide `sd` rather than declaring no effect. A wide, honest number is a better result than
  a null when something is at stake.
- Wide means `sd` at least the size of `mean`, and never below the minimum the tool names. A
  wide estimate that rests on one source is accepted; it does not need a second document.
- The mechanism must still rest on cited claims; use `propose_exposure_estimate` when the link to
  the target needs a fact about its business. Search the claims (`query_claims`) and the sources
  for the target's sector before concluding nothing applies.
- Keep `declare_no_effect` for targets with genuinely nothing at stake: no sourced policy area
  or mechanism touches the business at all.
- If a propose tool refuses your call (for example "sd ... is too narrow ... use at least X", or
  a rationale id problem), read the reason, fix exactly that (widen `sd` to at least the minimum
  it names, write ids in full, cite what you mention) and call the same tool again. Do not switch
  to `declare_no_effect` because a proposal was refused.
