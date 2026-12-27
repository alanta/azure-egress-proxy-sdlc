# Tasks

## 1. The two fixes

- [x] 1.1 Let the packages an SDK sets follow an SDK target ("Let the packages an SDK sets follow an SDK target"). In `nuget_check.moves`, a target that is a project's MSBuild SDK declaration gives the packages from `_Lock.implicit` in that project's lock file, also when the unit has no `locked:` target. `check.compare` accepts each at the target's version or gone, and lists it with the transitive changes. Test the requirement's three scenarios and the undecidable case. **opus high**, review **opus high**.
- [x] 1.2 Carry the commit SHA from the scan to the target ("Record the commit of a pinned action's candidate"). `renovate._lookup` keeps `newDigest` as `digest` for a pinned action, `selection._target` copies it, both schemas allow it, and it joins the identifying target fields (`prepare_record.TARGET_FIELDS` and its users in `branch`, `integration_branch`, `marker` and `prepare/run`), present only when the target has one. Test both scenarios, and that two SHAs of one tag are different targets. **opus medium**, review **opus high**.
- [x] 1.3 Apply and check pinned actions ("Update actions pinned by commit SHA", "Report units without an applier"). `apply._locate` and `apply._edit` replace the SHA after the action's name and the version in the comment; a SHA must be 40 hex digits. `check._target` requires the target's SHA. Update the module docstring of `apply` and the `no_applier_yet` row in `docs/running-a-prepare.md`. Test every scenario of both requirements. **opus high**, review **opus high**.
- [x] 1.4 Keep Aspire's build tools quiet in the sandbox (design decision 4): two settings in `containers/agent/Dockerfile`. Verify: the scratch solution on Aspire 17 builds in the sandbox, and the proxy refuses nothing.

## 2. End to end

- [x] 2.1 Run the January batch on scratch again, with `--date 2027-01-01` and the hosted run's options, on a new scratch commit so that the Aspire unit is tried again. Verify: the release PR holds `nuget-aspire.apphost.sdk` and `actions-minor-patch`; each action's SHA is the commit its tag names on GitHub; CI and the dry run pass. **sonnet medium**.
