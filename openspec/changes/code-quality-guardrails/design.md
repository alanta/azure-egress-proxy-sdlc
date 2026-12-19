# Design

## Decisions

1. **A function's size is its whole span** (first decorator to last line). A nested def counts toward its outer function and is also checked on its own, so extracting a nested def never hides size.
2. **Keys are `path` for a module and `path::Qualified.name` for a function.** Two defs with the same qualified name count as the larger one.
3. **The baseline is hand-edited, and every entry has a `why`.** Sizes are indicators: an exceeder passes when listed with a reason, so the exception shows in a reviewed diff. An entry may not grow past its recorded size, and one that now fits must be removed. No complexity or argument-count rules run in CI.
4. **Stdlib only, run with `python3` in the lint job,** so it needs nothing beyond the checkout.
