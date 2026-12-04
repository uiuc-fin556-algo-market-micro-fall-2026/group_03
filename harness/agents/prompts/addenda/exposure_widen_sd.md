
## A narrow sd is widened, not refused (this scenario)

- When the `sd` you give `propose_exposure_estimate` is below its minimum, the tool does not
  refuse the call: it stores the estimate with `sd` widened to the minimum and says so in the
  result's `note`.
- Do not call the tool again only to widen `sd`. Call it again only if the widened interval no
  longer says what you mean, for example because your `mean` should change too.
- Everything else about the estimate is checked as before, and other refusals still need a fix.
