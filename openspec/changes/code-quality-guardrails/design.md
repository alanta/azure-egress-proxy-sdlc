# Design

## Decisions

1. **A function's size is its whole span** (first decorator to last line). A nested def counts toward its outer function and is also checked on its own, so extracting a nested def never hides size.
2. **Keys are `path` for a module and `path::Qualified.name` for a function.** Two defs with the same qualified name count as the larger one.
3. **The baseline is hand-edited.** There is no update flag, so every change to it shows in review. A listed item may shrink but not grow; one that now fits must be removed, so the baseline only tightens.
4. **Stdlib only, run with `python3` in the lint job,** so it needs nothing beyond the checkout.
