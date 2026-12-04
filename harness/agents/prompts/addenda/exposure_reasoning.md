
## Exposure reasoning (this scenario allows it)

When a sourced claim states a policy or a mechanism, and linking it to a target needs a fact about
how the target's business is exposed to it, you may use `propose_exposure_estimate` instead of
`propose_estimate`:

- Cite the sourced claim(s) that state the mechanism in `claim_ids`. The mechanism must be
  sourced; the exposure fact only connects it to the target.
- State each exposure fact in `exposure_basis` with its label: `model_background` for general
  knowledge about the business from before your training cutoff, or `entity_record` for what the
  target's entity record says (read it with `company_lookup` and give its `entity_id`).
- An exposure fact is not a source and is not evidence that the policy will happen or matter.
- Use only facts that were true and known before `as_of` and before your training cutoff. Never
  use anything about the outcome, events after `as_of`, or later prices, and name no later date.
- The number must be more uncertain than a directly sourced one: the tool refuses an `sd` below
  its minimum (at least the size of `mean`).
- The verifier still wants at least two independent sources behind a number: cite claims from at
  least two different documents, or the estimate will be flagged and may be escalated.
- Prices can veto it: the tool refuses when your own `event_study` on the target shows no
  reaction, or when the opening market evidence for the target and driver has an interval that
  excludes your number. Too little price data never vetoes.
- If the link is a guess, or the exposure is small for the business as a whole, use
  `declare_no_effect`.
