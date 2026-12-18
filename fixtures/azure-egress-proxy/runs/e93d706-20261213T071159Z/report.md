# Dependency scan of alanta/azure-egress-proxy

| | |
|---|---|
| Repository | alanta/azure-egress-proxy |
| Ref | main |
| Commit | e93d7062b075352f151f8e6b5a15f60913e7bd98 |
| Scanned at | 2026-12-13T07:11:59+00:00 |
| Update policy | trial file policies/azure-egress-proxy.renovate.json5, supplied for this scan |
| Tools | renovate 44.264.1, dotnet 10.0, go 1.27, osv-scanner 2.7.1, govulncheck v1.8.0, go toolchain for govulncheck (proxy/go.mod, linux/amd64, linux/arm64) go1.25.14, govulncheck database `https://vuln.go.dev` 2026-12-11T21:51:05Z, endoflife.date v1 (details under Tools) |
| Record schema | version 3 |

## Summary

- **End of life:** 1 line in use:
  - go 1.25: ended 2026-08-19; still supported: 1.26, 1.27 (proxy/Dockerfile:5, .github/workflows/ci.yml:134, .github/workflows/ci.yml:160, .github/workflows/release.yml:86, proxy/go.mod:3)
- **Nearing end of life:** none found, but 2 lines are unknown
- **Reachable vulnerabilities:** 24 advisories on 3 dependencies (6 advisories with reachability unknown):
  - github.com/klauspost/compress v1.19.2 (proxy/go.mod:30): GO-2026-6865; 1 reachable; fixed in v1.20.2; an in-scope candidate reaches the fix: yes
  - golang.org/x/net v0.58.0 (proxy/go.mod:47): GO-2026-6603, GO-2026-6610, GO-2026-6611, GO-2026-6612, GO-2026-6617, GO-2026-7051, GO-2026-7052; 7 reachable; fixed in v0.60.0 / fixed in v0.64.0; an in-scope candidate reaches the fix: yes
  - go 1.25.14 (proxy/go.mod:3): GO-2026-6603, GO-2026-6605, GO-2026-6607, GO-2026-6608, GO-2026-6610, GO-2026-6611, GO-2026-6612, GO-2026-6613, GO-2026-6617, GO-2026-6809, GO-2026-6859, GO-2026-7037, GO-2026-7039, GO-2026-7049, GO-2026-7051, GO-2026-7052; 16 reachable; fixed in 1.26.9 / fixed in 1.26.10 / fixed in 1.26.11 / fixed in 1.26.12; an in-scope candidate reaches the fix: yes
- **Would prepare:** 9 units (1 breaking), 2 reasons not prepared, listed under Would prepare; the batch window is closed on 2026-12-13, the next one opens 2027-01-01
- **Inconsistent declarations:** 0 of 3 logical dependencies
- **Unknown:** 4:
  - 101 of 237 dependencies not looked up (skipped), with the reasons under Not looked up
  - whether newer versions exist for 9 dependencies not looked up, whose only candidates are their advisories' fixes
  - reachability of 6 advisories
  - lifecycle of 2 lines
- **Coverage gaps:** 1, all listed under Coverage gaps
- **Totals:** 237 dependencies, 100 update candidates (86 in scope, 14 held by policy), 39 advisories on 10 dependencies

## Would prepare

Decided from this record on 2026-12-13 (UTC). Nothing is prepared by the scan itself.

- **Batch window:** days 1 to 7 of every month; closed on 2026-12-13; the next one opens 2027-01-01
- **Minimum release age for batch updates:** 7 days

### security-go-github.com-klauspost-compress

- **Reason:** security
- **Breaking:** no

| Dependency | File | Current | Update | Target | Release age |
|---|---|---|---|---|---|
| github.com/klauspost/compress | proxy/go.mod:30 | v1.19.2 | minor | v1.20.2 | age unknown |

Evidence:

- Advisory GO-2026-6865 on github.com/klauspost/compress v1.19.2 (proxy/go.mod:30): fixed in v1.20.2; also CVE-2026-116591, GHSA-fpmh-frq8-7rj8; reachability reachable; from osv; Dependabot alerts 17

### security-go-golang.org-x-crypto

- **Reason:** security
- **Breaking:** no

| Dependency | File | Current | Update | Target | Release age |
|---|---|---|---|---|---|
| golang.org/x/crypto | proxy/go.mod:45 | v0.55.0 | minor | v0.58.1-0.20261009181718-2f1f834330b2 | age unknown |

Evidence:

- Advisory GO-2026-5932 on golang.org/x/crypto v0.55.0 (proxy/go.mod:45): fixed in v0.58.1-0.20261009181718-2f1f834330b2; reachability not reachable; from osv
- Advisory GO-2026-6354 on golang.org/x/crypto v0.55.0 (proxy/go.mod:45): fixed in v0.56.0; also CVE-2026-78662; reachability not reachable; from osv
- Advisory GO-2026-6355 on golang.org/x/crypto v0.55.0 (proxy/go.mod:45): fixed in v0.56.0; also CVE-2026-56855; reachability not reachable; from osv

### security-go-golang.org-x-net

- **Reason:** security
- **Breaking:** no

| Dependency | File | Current | Update | Target | Release age |
|---|---|---|---|---|---|
| golang.org/x/net | proxy/go.mod:47 | v0.58.0 | minor | v0.64.0 | age unknown |

Evidence:

- Advisory GO-2026-6603 on golang.org/x/net v0.58.0 (proxy/go.mod:47): fixed in v0.60.0; also BIT-golang-2026-78659, CVE-2026-78659; reachability reachable; from osv
- Advisory GO-2026-6610 on golang.org/x/net v0.58.0 (proxy/go.mod:47): fixed in v0.60.0; also BIT-golang-2026-78660, CVE-2026-78660; reachability reachable; from osv
- Advisory GO-2026-6611 on golang.org/x/net v0.58.0 (proxy/go.mod:47): fixed in v0.60.0; also BIT-golang-2026-78669, CVE-2026-78669; reachability reachable; from osv
- Advisory GO-2026-6612 on golang.org/x/net v0.58.0 (proxy/go.mod:47): fixed in v0.60.0; also BIT-golang-2026-78663, CVE-2026-78663; reachability reachable; from osv
- Advisory GO-2026-6617 on golang.org/x/net v0.58.0 (proxy/go.mod:47): fixed in v0.60.0; also BIT-golang-2026-97032, CVE-2026-97032; reachability reachable; from osv
- Advisory GO-2026-6860 on golang.org/x/net v0.58.0 (proxy/go.mod:47): fixed in v0.62.0; also CVE-2026-78661; reachability not reachable; from osv
- Advisory GO-2026-6866 on golang.org/x/net v0.58.0 (proxy/go.mod:47): fixed in v0.62.0; also CVE-2026-97045; reachability not reachable; from osv
- Advisory GO-2026-7051 on golang.org/x/net v0.58.0 (proxy/go.mod:47): fixed in v0.64.0; also CVE-2026-97044; reachability reachable; from osv
- Advisory GO-2026-7052 on golang.org/x/net v0.58.0 (proxy/go.mod:47): fixed in v0.64.0; also CVE-2026-97047; reachability reachable; from osv

### security-nuget-aspire.dashboard.sdk.linux-x64

- **Reason:** security
- **Breaking:** no

| Dependency | File | Current | Update | Target | Release age |
|---|---|---|---|---|---|
| Aspire.Dashboard.Sdk.linux-x64 | src/AppHost/packages.lock.json:5 | 13.5.4 | minor | 13.6.5 | age unknown |

Evidence:

- Advisory GHSA-4g86-54fm-h9h8 on Aspire.Dashboard.Sdk.linux-x64 13.5.4 (src/AppHost/packages.lock.json:5): fixed in 13.6.5; also CVE-2026-118740; reachability unknown; from osv

### security-nuget-aspire.hosting

- **Reason:** security
- **Breaking:** no

| Dependency | File | Current | Update | Target | Release age |
|---|---|---|---|---|---|
| Aspire.Hosting | src/AppHost/packages.lock.json:56 | 13.5.4 | minor | 13.6.5 | age unknown |

Evidence:

- Advisory GHSA-f7vh-h5g3-7jrh on Aspire.Hosting 13.5.4 (src/AppHost/packages.lock.json:56): fixed in 13.6.5; also CVE-2026-120006; reachability unknown; from osv

### security-nuget-aspire.hosting.apphost

- **Reason:** security
- **Breaking:** no

| Dependency | File | Current | Update | Target | Release age |
|---|---|---|---|---|---|
| Aspire.Hosting.AppHost | src/AppHost/packages.lock.json:11 | 13.5.4 | minor | 13.6.5 | age unknown |

Evidence:

- Advisory GHSA-f7vh-h5g3-7jrh on Aspire.Hosting.AppHost 13.5.4 (src/AppHost/packages.lock.json:11): fixed in 13.6.5; also CVE-2026-120006; reachability unknown; from osv

### security-nuget-messagepack

- **Reason:** security
- **Breaking:** no

| Dependency | File | Current | Update | Target | Release age |
|---|---|---|---|---|---|
| MessagePack | src/AppHost/packages.lock.json:210 | 2.5.302 | patch | 2.5.303 | age unknown |

Evidence:

- Advisory GHSA-qhrr-8q5h-9q3h on MessagePack 2.5.302 (src/AppHost/packages.lock.json:210): fixed in 2.5.303; also CVE-2026-92707; reachability unknown; from osv

### security-nuget-microsoft.bcl.cryptography

- **Reason:** security
- **Breaking:** no

| Dependency | File | Current | Update | Target | Release age |
|---|---|---|---|---|---|
| Microsoft.Bcl.Cryptography | src/ControlPlane.Tests/packages.lock.json:88 | 10.0.2 | patch | 10.0.16 | age unknown |
| Microsoft.Bcl.Cryptography | src/ControlPlane/packages.lock.json:69 | 10.0.2 | patch | 10.0.16 | age unknown |

Evidence:

- Advisory GHSA-jhxf-6qff-p2jg on Microsoft.Bcl.Cryptography 10.0.2 (src/ControlPlane.Tests/packages.lock.json:88): fixed in 10.0.16; also CVE-2026-128145; reachability unknown; from osv
- Advisory GHSA-jhxf-6qff-p2jg on Microsoft.Bcl.Cryptography 10.0.2 (src/ControlPlane/packages.lock.json:69): fixed in 10.0.16; also CVE-2026-128145; reachability unknown; from osv

### lifecycle-go-1.25

- **Reason:** lifecycle, security
- **Breaking:** yes

| Dependency | File | Current | Update | Target | Release age |
|---|---|---|---|---|---|
| docker.io/library/golang | proxy/Dockerfile:5 | 1.25-alpine | minor | 1.27-alpine | age unknown |
| go | .github/workflows/ci.yml:134 | 1.25 | minor | 1.27 | 4 days old |
| go | .github/workflows/ci.yml:160 | 1.25 | minor | 1.27 | 4 days old |
| go | .github/workflows/release.yml:86 | 1.25 | minor | 1.27 | 4 days old |
| go | proxy/go.mod:3 | 1.25.14 | minor | 1.27.5 | 5 days old |

Evidence:

- Advisory GO-2026-6599 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-94448; reachability not reachable; from govulncheck
- Advisory GO-2026-6600 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-97030; reachability not reachable; from govulncheck
- Advisory GO-2026-6603 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-78659; reachability reachable; from govulncheck
- Advisory GO-2026-6604 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-56857; reachability not reachable; from govulncheck
- Advisory GO-2026-6605 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-56866; reachability reachable; from govulncheck
- Advisory GO-2026-6607 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-97031; reachability reachable; from govulncheck
- Advisory GO-2026-6608 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-94440; reachability reachable; from govulncheck
- Advisory GO-2026-6609 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-78667; reachability not reachable; from govulncheck
- Advisory GO-2026-6610 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-78660; reachability reachable; from govulncheck
- Advisory GO-2026-6611 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-78669; reachability reachable; from govulncheck
- Advisory GO-2026-6612 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-78663; reachability reachable; from govulncheck
- Advisory GO-2026-6613 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-94439; reachability reachable; from govulncheck
- Advisory GO-2026-6617 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.9; also CVE-2026-97032; reachability reachable; from govulncheck
- Advisory GO-2026-6809 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.10; also CVE-2026-111943; reachability reachable; from govulncheck
- Advisory GO-2026-6859 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.11; also CVE-2026-97054; reachability reachable; from govulncheck
- Advisory GO-2026-7037 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.12; also CVE-2026-97048; reachability reachable; from govulncheck
- Advisory GO-2026-7039 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.12; also CVE-2026-97049; reachability reachable; from govulncheck
- Advisory GO-2026-7049 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.12; also CVE-2026-97053; reachability reachable; from govulncheck
- Advisory GO-2026-7051 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.12; also CVE-2026-97044; reachability reachable; from govulncheck
- Advisory GO-2026-7052 on go 1.25.14 (proxy/go.mod:3): fixed in 1.26.12; also CVE-2026-97047; reachability reachable; from govulncheck
- Lifecycle: go 1.25 is end of life, 2026-08-19; still supported: 1.26, 1.27

### Not prepared

#### Not evaluated: data is missing

- **python 3.12-alpine (mock-idp/Dockerfile:1); docker.io/library/golang 1.25-alpine (proxy/Dockerfile:5); alpine-linux alpine:** 'alpine' names no release: it follows whichever one the image was last built on.
- **ubuntu latest (.github/workflows/allowlist.yml:19); ubuntu latest (.github/workflows/ci.yml:20); ubuntu latest (.github/workflows/ci.yml:93); ubuntu latest (.github/workflows/ci.yml:107); ubuntu latest (.github/workflows/ci.yml:120); ubuntu latest (.github/workflows/ci.yml:143); ubuntu latest (.github/workflows/ci.yml:148); ubuntu latest (.github/workflows/ci.yml:174); ubuntu latest (.github/workflows/ci.yml:198); ubuntu latest (.github/workflows/ci.yml:215); ubuntu latest (.github/workflows/deploy.yml:23); ubuntu latest (.github/workflows/images.yml:35); ubuntu latest (.github/workflows/release.yml:25); ubuntu latest:** No lifecycle mapping: the table in sdlc/lifecycle.py doesn't link it to an endoflife.date product.

## Lifecycle

From endoflife.date, read at 2026-12-13T07:14:00+00:00: `https://endoflife.date/api/v1/products/dotnet`, `https://endoflife.date/api/v1/products/python`, `https://endoflife.date/api/v1/products/go`, `https://endoflife.date/api/v1/products/debian`, `https://endoflife.date/api/v1/products/ubuntu`.

| State | Product | Line | End of life | Still supported | Used in |
|---|---|---|---|---|---|
| end of life | go | 1.25 | 2026-08-19 | 1.26, 1.27 | proxy/Dockerfile:5, .github/workflows/ci.yml:134, .github/workflows/ci.yml:160, .github/workflows/release.yml:86, proxy/go.mod:3 |
| supported | dotnet | 10 | 2028-11-14 | 10, 11 | .devcontainer/Dockerfile:1, src/ControlPlane/Dockerfile:1, src/ControlPlane/Dockerfile:16, src/Portal/Dockerfile:1, src/Portal/Dockerfile:16, src/SampleApp/Dockerfile:1, src/SampleApp/Dockerfile:17, .github/workflows/ci.yml:183 |
| supported | ubuntu | 24.04 | 2029-05-31 | 22.04, 24.04, 26.04, 26.10 | .devcontainer/Dockerfile:1 |
| supported | python | 3.12 | 2028-10-31 | 3.11, 3.12, 3.13, 3.14, 3.15 | mock-idp/Dockerfile:1 |
| supported | debian | 12 | 2028-06-30 | 12, 13 | proxy/Dockerfile:26 |
| unknown | alpine-linux | alpine | unknown: 'alpine' names no release: it follows whichever one the image was last built on. |  | mock-idp/Dockerfile:1, proxy/Dockerfile:5 |
| unknown | ubuntu | latest | unknown: No lifecycle mapping: the table in sdlc/lifecycle.py doesn't link it to an endoflife.date product. |  | .github/workflows/allowlist.yml:19, .github/workflows/ci.yml:20, .github/workflows/ci.yml:93, .github/workflows/ci.yml:107, .github/workflows/ci.yml:120, .github/workflows/ci.yml:143, .github/workflows/ci.yml:148, .github/workflows/ci.yml:174, .github/workflows/ci.yml:198, .github/workflows/ci.yml:215, .github/workflows/deploy.yml:23, .github/workflows/images.yml:35, .github/workflows/release.yml:25 |

## Vulnerabilities

39 advisories on 10 dependencies (20 from govulncheck, 19 from osv).
Reachability, from govulncheck for Go: 24 reachable, 6 unknown, 9 not reachable.

| Advisory | Dependency | Where | Reachability | Fix | In-scope candidate reaches fix | Source | Dependabot alerts |
|---|---|---|---|---|---|---|---|
| GO-2026-6865 (CVE-2026-116591, GHSA-fpmh-frq8-7rj8) | github.com/klauspost/compress v1.19.2 | proxy/go.mod:30 | reachable | fixed in v1.20.2 | yes | osv | #17 |
| GO-2026-6603 (BIT-golang-2026-78659, CVE-2026-78659) | golang.org/x/net v0.58.0 | proxy/go.mod:47 | reachable | fixed in v0.60.0 | yes | osv |  |
| GO-2026-6610 (BIT-golang-2026-78660, CVE-2026-78660) | golang.org/x/net v0.58.0 | proxy/go.mod:47 | reachable | fixed in v0.60.0 | yes | osv |  |
| GO-2026-6611 (BIT-golang-2026-78669, CVE-2026-78669) | golang.org/x/net v0.58.0 | proxy/go.mod:47 | reachable | fixed in v0.60.0 | yes | osv |  |
| GO-2026-6612 (BIT-golang-2026-78663, CVE-2026-78663) | golang.org/x/net v0.58.0 | proxy/go.mod:47 | reachable | fixed in v0.60.0 | yes | osv |  |
| GO-2026-6617 (BIT-golang-2026-97032, CVE-2026-97032) | golang.org/x/net v0.58.0 | proxy/go.mod:47 | reachable | fixed in v0.60.0 | yes | osv |  |
| GO-2026-7051 (CVE-2026-97044) | golang.org/x/net v0.58.0 | proxy/go.mod:47 | reachable | fixed in v0.64.0 | yes | osv |  |
| GO-2026-7052 (CVE-2026-97047) | golang.org/x/net v0.58.0 | proxy/go.mod:47 | reachable | fixed in v0.64.0 | yes | osv |  |
| GO-2026-6603 (CVE-2026-78659) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6605 (CVE-2026-56866) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6607 (CVE-2026-97031) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6608 (CVE-2026-94440) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6610 (CVE-2026-78660) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6611 (CVE-2026-78669) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6612 (CVE-2026-78663) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6613 (CVE-2026-94439) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6617 (CVE-2026-97032) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6809 (CVE-2026-111943) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.10 | yes | govulncheck |  |
| GO-2026-6859 (CVE-2026-97054) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.11 | yes | govulncheck |  |
| GO-2026-7037 (CVE-2026-97048) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.12 | yes | govulncheck |  |
| GO-2026-7039 (CVE-2026-97049) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.12 | yes | govulncheck |  |
| GO-2026-7049 (CVE-2026-97053) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.12 | yes | govulncheck |  |
| GO-2026-7051 (CVE-2026-97044) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.12 | yes | govulncheck |  |
| GO-2026-7052 (CVE-2026-97047) | go 1.25.14 | proxy/go.mod:3 | reachable | fixed in 1.26.12 | yes | govulncheck |  |
| GHSA-4g86-54fm-h9h8 (CVE-2026-118740) | Aspire.Dashboard.Sdk.linux-x64 13.5.4 | src/AppHost/packages.lock.json:5 | unknown | fixed in 13.6.5 | yes | osv |  |
| GHSA-f7vh-h5g3-7jrh (CVE-2026-120006) | Aspire.Hosting 13.5.4 | src/AppHost/packages.lock.json:56 | unknown | fixed in 13.6.5 | yes | osv |  |
| GHSA-f7vh-h5g3-7jrh (CVE-2026-120006) | Aspire.Hosting.AppHost 13.5.4 | src/AppHost/packages.lock.json:11 | unknown | fixed in 13.6.5 | yes | osv |  |
| GHSA-qhrr-8q5h-9q3h (CVE-2026-92707) | MessagePack 2.5.302 | src/AppHost/packages.lock.json:210 | unknown | fixed in 2.5.303 | yes | osv |  |
| GHSA-jhxf-6qff-p2jg (CVE-2026-128145) | Microsoft.Bcl.Cryptography 10.0.2 | src/ControlPlane.Tests/packages.lock.json:88 | unknown | fixed in 10.0.16 | yes | osv |  |
| GHSA-jhxf-6qff-p2jg (CVE-2026-128145) | Microsoft.Bcl.Cryptography 10.0.2 | src/ControlPlane/packages.lock.json:69 | unknown | fixed in 10.0.16 | yes | osv |  |
| GO-2026-5932 | golang.org/x/crypto v0.55.0 | proxy/go.mod:45 | not reachable | fixed in v0.58.1-0.20261009181718-2f1f834330b2 | yes | osv |  |
| GO-2026-6354 (CVE-2026-78662) | golang.org/x/crypto v0.55.0 | proxy/go.mod:45 | not reachable | fixed in v0.56.0 | yes | osv |  |
| GO-2026-6355 (CVE-2026-56855) | golang.org/x/crypto v0.55.0 | proxy/go.mod:45 | not reachable | fixed in v0.56.0 | yes | osv |  |
| GO-2026-6860 (CVE-2026-78661) | golang.org/x/net v0.58.0 | proxy/go.mod:47 | not reachable | fixed in v0.62.0 | yes | osv |  |
| GO-2026-6866 (CVE-2026-97045) | golang.org/x/net v0.58.0 | proxy/go.mod:47 | not reachable | fixed in v0.62.0 | yes | osv |  |
| GO-2026-6599 (CVE-2026-94448) | go 1.25.14 | proxy/go.mod:3 | not reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6600 (CVE-2026-97030) | go 1.25.14 | proxy/go.mod:3 | not reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6604 (CVE-2026-56857) | go 1.25.14 | proxy/go.mod:3 | not reachable | fixed in 1.26.9 | yes | govulncheck |  |
| GO-2026-6609 (CVE-2026-78667) | go 1.25.14 | proxy/go.mod:3 | not reachable | fixed in 1.26.9 | yes | govulncheck |  |

### Dependabot alerts

Read at 2026-12-13T07:13:59+00:00. They describe the default branch as Dependabot last analysed it: main at e93d706, the scanned commit.

1 open alert: 1 match the scan's advisories in the same file, 0 only in another file, 0 don't. 38 of the scan's 39 advisories have no open alert.

| Alert | Advisory | Package | Manifest | Fix | Result |
|---|---|---|---|---|---|
| #17 | GHSA-fpmh-frq8-7rj8 | github.com/klauspost/compress | proxy/go.mod | fixed in 1.20.2 | matched |

## Declared versions

Every logical dependency compared is declared consistently.

### What was compared

| Logical dependency | Result | Declarations compared |
|---|---|---|
| Go toolchain | consistent | docker.io/library/golang 1.25-alpine (proxy/Dockerfile:5), go 1.25 (.github/workflows/ci.yml:134), go 1.25 (.github/workflows/ci.yml:160), go 1.25 (.github/workflows/release.yml:86), go 1.25.14 (proxy/go.mod:3) |
| .NET | consistent | mcr.microsoft.com/devcontainers/dotnet 2.2.3-10.0-noble (.devcontainer/Dockerfile:1), mcr.microsoft.com/dotnet/sdk 10.0 (src/ControlPlane/Dockerfile:1), mcr.microsoft.com/dotnet/aspnet 10.0 (src/ControlPlane/Dockerfile:16), mcr.microsoft.com/dotnet/sdk 10.0 (src/Portal/Dockerfile:1), mcr.microsoft.com/dotnet/aspnet 10.0 (src/Portal/Dockerfile:16), mcr.microsoft.com/dotnet/sdk 10.0 (src/SampleApp/Dockerfile:1), mcr.microsoft.com/dotnet/aspnet 10.0 (src/SampleApp/Dockerfile:17), dotnet-sdk 10.0.x (.github/workflows/ci.yml:183) |
| Aspire | consistent | Aspire.AppHost.Sdk 13.5.4 (src/AppHost/AppHost.csproj:1), Aspire.Cli 13.5.4 (.devcontainer/Dockerfile:4) |

## Update candidates

100 candidates on 84 dependencies: 86 in scope, 14 held by policy. Dependencies whose lookup failed have no candidates; they are listed under Inventory as unknown.

9 candidates are marked advisory's fix: the fixed version an advisory names, not a version a lookup found, so a newer one may exist.

### Held by policy

| Dependency | Where | Current | Type | Candidate | Held by |
|---|---|---|---|---|---|
| dotnet-sdk | .github/workflows/ci.yml:183 | 10.0.x | major | 11.0.x | .NET SDK and images stay on the .NET runtime's major |
| Microsoft.AspNetCore.Authentication.JwtBearer | Directory.Packages.props:25 | 10.0.12 | major | 11.0.1 | NuGet packages stay on the .NET runtime's major |
| Microsoft.AspNetCore.Mvc.Testing | Directory.Packages.props:26 | 10.0.12 | major | 11.0.1 | NuGet packages stay on the .NET runtime's major |
| Microsoft.AspNetCore.OpenApi | Directory.Packages.props:27 | 10.0.12 | major | 11.0.1 | NuGet packages stay on the .NET runtime's major |
| Microsoft.Extensions.Http | Directory.Packages.props:28 | 10.0.12 | major | 11.0.1 | NuGet packages stay on the .NET runtime's major |
| Microsoft.Extensions.Http.Resilience | Directory.Packages.props:29 | 10.10.0 | major | 11.1.0 | NuGet packages stay on the .NET runtime's major |
| Microsoft.Extensions.ServiceDiscovery | Directory.Packages.props:30 | 10.10.0 | major | 11.1.0 | NuGet packages stay on the .NET runtime's major |
| Microsoft.OpenApi | Directory.Packages.props:34 | 2.12.2 | major | 3.11.1 | Microsoft.OpenApi stays on 2.x |
| mcr.microsoft.com/dotnet/sdk | src/ControlPlane/Dockerfile:1 | 10.0 | major | 11.0 | .NET SDK and images stay on the .NET runtime's major |
| mcr.microsoft.com/dotnet/aspnet | src/ControlPlane/Dockerfile:16 | 10.0 | major | 11.0 | .NET SDK and images stay on the .NET runtime's major |
| mcr.microsoft.com/dotnet/sdk | src/Portal/Dockerfile:1 | 10.0 | major | 11.0 | .NET SDK and images stay on the .NET runtime's major |
| mcr.microsoft.com/dotnet/aspnet | src/Portal/Dockerfile:16 | 10.0 | major | 11.0 | .NET SDK and images stay on the .NET runtime's major |
| mcr.microsoft.com/dotnet/sdk | src/SampleApp/Dockerfile:1 | 10.0 | major | 11.0 | .NET SDK and images stay on the .NET runtime's major |
| mcr.microsoft.com/dotnet/aspnet | src/SampleApp/Dockerfile:17 | 10.0 | major | 11.0 | .NET SDK and images stay on the .NET runtime's major |

### In scope

| Dependency | Where | Current | Type | Candidate |
|---|---|---|---|---|
| mcr.microsoft.com/devcontainers/dotnet | .devcontainer/Dockerfile:1 | 2.2.3-10.0-noble | minor | 2.3.5-10.0-noble |
| mcr.microsoft.com/devcontainers/dotnet | .devcontainer/Dockerfile:1 | 2.2.3-10.0-noble | major | 3.0.1-10.0-noble |
| Aspire.Cli | .devcontainer/Dockerfile:4 | 13.5.4 | minor | 13.6.5 |
| Aspire.Cli | .devcontainer/Dockerfile:4 | 13.5.4 | major | 17.0.1 |
| ghcr.io/devcontainers/features/docker-in-docker | .devcontainer/devcontainer.json:13 | 2 | major | 4 |
| ghcr.io/devcontainers/features/docker-in-docker | .devcontainer/worktree/devcontainer.json:17 | 2 | major | 4 |
| azure/login | .github/workflows/allowlist.yml:56 | v3.0.2 | minor | v3.1.0 |
| actions/setup-go | .github/workflows/ci.yml:132 | v7 | digest | v7 |
| go | .github/workflows/ci.yml:134 | 1.25 | minor | 1.27 |
| actions/setup-go | .github/workflows/ci.yml:156 | v7 | digest | v7 |
| go | .github/workflows/ci.yml:160 | 1.25 | minor | 1.27 |
| golang.org/x/vuln/cmd/govulncheck | .github/workflows/ci.yml:165 | v1.7.0 | minor | v1.11.0 |
| actions/setup-dotnet | .github/workflows/ci.yml:181 | v6 | digest | v6 |
| azure/login | .github/workflows/deploy.yml:69 | v3.0.2 | minor | v3.1.0 |
| docker/setup-qemu-action | .github/workflows/images.yml:60 | v4.3.0 | minor | v4.4.0 |
| docker/setup-buildx-action | .github/workflows/images.yml:61 | v4.3.0 | minor | v4.4.1 |
| docker/login-action | .github/workflows/images.yml:65 | v4 | digest | v4 |
| actions/setup-go | .github/workflows/release.yml:80 | v7 | digest | v7 |
| go | .github/workflows/release.yml:86 | 1.25 | minor | 1.27 |
| actions/upload-artifact | .github/workflows/release.yml:106 | v7 | digest | v7 |
| softprops/action-gh-release | .github/workflows/release.yml:114 | v3.0.3 | patch | v3.0.6 |
| Azure.Core | Directory.Packages.props:14 | 1.62.0 | minor | 1.65.0 |
| Azure.ResourceManager.Compute | Directory.Packages.props:21 | 1.17.0 | minor | 1.19.0 |
| Azure.ResourceManager.Network | Directory.Packages.props:22 | 1.17.0 | minor | 1.18.0 |
| Azure.Storage.Blobs | Directory.Packages.props:23 | 12.29.2 | minor | 12.30.2 |
| coverlet.collector | Directory.Packages.props:24 | 10.0.1 | minor | 10.1.1 |
| Microsoft.AspNetCore.Authentication.JwtBearer | Directory.Packages.props:25 | 10.0.12 | patch | 10.0.16 |
| Microsoft.AspNetCore.Mvc.Testing | Directory.Packages.props:26 | 10.0.12 | patch | 10.0.16 |
| Microsoft.AspNetCore.OpenApi | Directory.Packages.props:27 | 10.0.12 | patch | 10.0.16 |
| Microsoft.Extensions.Http | Directory.Packages.props:28 | 10.0.12 | patch | 10.0.16 |
| Microsoft.Extensions.Http.Resilience | Directory.Packages.props:29 | 10.10.0 | minor | 10.11.1 |
| Microsoft.Extensions.ServiceDiscovery | Directory.Packages.props:30 | 10.10.0 | minor | 10.11.1 |
| Microsoft.NET.Test.Sdk | Directory.Packages.props:31 | 18.10.1 | patch | 18.10.2 |
| Microsoft.NET.Test.Sdk | Directory.Packages.props:31 | 18.10.1 | minor | 18.13.0 |
| Microsoft.OpenApi | Directory.Packages.props:34 | 2.12.2 | minor | 2.13.1 |
| OpenTelemetry.Exporter.OpenTelemetryProtocol | Directory.Packages.props:35 | 1.19.1 | minor | 1.21.0 |
| OpenTelemetry.Extensions.Hosting | Directory.Packages.props:36 | 1.19.1 | minor | 1.21.0 |
| OpenTelemetry.Instrumentation.AspNetCore | Directory.Packages.props:37 | 1.19.0 | minor | 1.21.0 |
| OpenTelemetry.Instrumentation.Http | Directory.Packages.props:38 | 1.19.0 | minor | 1.21.0 |
| OpenTelemetry.Instrumentation.Runtime | Directory.Packages.props:39 | 1.19.0 | minor | 1.21.0 |
| Scalar.AspNetCore | Directory.Packages.props:40 | 2.17.9 | patch | 2.17.14 |
| Scalar.AspNetCore | Directory.Packages.props:40 | 2.17.9 | minor | 2.21.0 |
| Scalar.AspNetCore | Directory.Packages.props:40 | 2.17.9 | major | 3.5.0 |
| System.IdentityModel.Tokens.Jwt | Directory.Packages.props:41 | 8.23.0 | minor | 8.25.0 |
| xunit.runner.visualstudio | Directory.Packages.props:43 | 4.0.0 | patch | 4.0.2 |
| avm/res/storage/storage-account | infra/bootstrap.bicep:62 | 0.33.1 | patch | 0.33.4 |
| avm/res/container-registry/registry | infra/bootstrap.bicep:119 | 0.13.1 | patch | 0.13.3 |
| Microsoft.Resources/resourceGroups | infra/main.bicep:147 | 2024-03-01 | major | 2024-07-01 |
| avm/res/network/network-security-group | infra/modules/hub.bicep:172 | 0.5.3 | patch | 0.5.4 |
| Microsoft.Network/loadBalancers | infra/modules/hub.bicep:327 | 2024-05-01 | major | 2024-10-01 |
| avm/res/storage/storage-account | infra/modules/hub.bicep:396 | 0.33.1 | patch | 0.33.4 |
| avm/res/compute/virtual-machine-scale-set | infra/modules/hub.bicep:494 | 0.11.1 | patch | 0.11.2 |
| avm/res/compute/virtual-machine-scale-set | infra/modules/hub.bicep:494 | 0.11.1 | minor | 0.12.0 |
| avm/res/network/network-security-group | infra/modules/mgmt.bicep:358 | 0.5.3 | patch | 0.5.4 |
| avm/res/app/managed-environment | infra/modules/mgmt.bicep:400 | 0.16.0 | minor | 0.17.1 |
| avm/res/app/container-app | infra/modules/mgmt.bicep:478 | 0.23.0 | patch | 0.23.1 |
| avm/res/app/container-app | infra/modules/mgmt.bicep:582 | 0.23.0 | patch | 0.23.1 |
| avm/res/operational-insights/workspace | infra/modules/observability.bicep:47 | 0.16.1 | patch | 0.16.2 |
| Microsoft.Network/virtualNetworks | infra/modules/peering.bicep:10 | 2025-01-01 | major | 2025-05-01 |
| Microsoft.Network/virtualNetworks/virtualNetworkPeerings | infra/modules/peering.bicep:14 | 2025-01-01 | major | 2025-05-01 |
| avm/res/network/network-security-group | infra/modules/spoke.bicep:244 | 0.5.3 | patch | 0.5.4 |
| avm/res/app/managed-environment | infra/modules/spoke.bicep:284 | 0.16.0 | minor | 0.17.1 |
| avm/res/app/container-app | infra/modules/spoke.bicep:342 | 0.23.0 | patch | 0.23.1 |
| python | mock-idp/Dockerfile:1 | 3.12-alpine | minor | 3.15-alpine |
| PyJWT | mock-idp/Dockerfile:2 | 2.15.0 | patch | 2.15.1 |
| docker.io/library/golang | proxy/Dockerfile:5 | 1.25-alpine | minor | 1.27-alpine |
| go | proxy/go.mod:3 | 1.25.14 | minor | 1.27.5 |
| github.com/Azure/azure-sdk-for-go/sdk/azcore | proxy/go.mod:6 | v1.23.1 | patch | v1.23.3 |
| github.com/Azure/azure-sdk-for-go/sdk/azcore | proxy/go.mod:6 | v1.23.1 | minor | v1.24.1 |
| github.com/Azure/azure-sdk-for-go/sdk/azidentity | proxy/go.mod:7 | v1.14.1 | minor | v1.15.0 |
| github.com/Azure/azure-sdk-for-go/sdk/storage/azblob | proxy/go.mod:8 | v1.8.1 | patch | v1.8.4 |
| github.com/MicahParks/keyfunc/v3 | proxy/go.mod:9 | v3.8.2 | minor | v3.9.2 |
| github.com/golang-jwt/jwt/v5 | proxy/go.mod:10 | v5.3.1 | minor | v5.4.0 |
| github.com/stripe/smokescreen | proxy/go.mod:12 | v0.1.0 | minor | v0.2.0 |
| github.com/stripe/smokescreen | proxy/go.mod:12 | v0.1.0 | major | v1.0.1 |
| github.com/klauspost/compress | proxy/go.mod:30 | v1.19.2 | minor | v1.20.2 (advisory's fix) |
| golang.org/x/crypto | proxy/go.mod:45 | v0.55.0 | minor | v0.58.1-0.20261009181718-2f1f834330b2 (advisory's fix) |
| golang.org/x/net | proxy/go.mod:47 | v0.58.0 | minor | v0.64.0 (advisory's fix) |
| Aspire.AppHost.Sdk | src/AppHost/AppHost.csproj:1 | 13.5.4 | minor | 13.6.5 |
| Aspire.AppHost.Sdk | src/AppHost/AppHost.csproj:1 | 13.5.4 | major | 17.0.1 |
| Aspire.Dashboard.Sdk.linux-x64 | src/AppHost/packages.lock.json:5 | 13.5.4 | minor | 13.6.5 (advisory's fix) |
| Aspire.Hosting.AppHost | src/AppHost/packages.lock.json:11 | 13.5.4 | minor | 13.6.5 (advisory's fix) |
| Aspire.Hosting | src/AppHost/packages.lock.json:56 | 13.5.4 | minor | 13.6.5 (advisory's fix) |
| MessagePack | src/AppHost/packages.lock.json:210 | 2.5.302 | patch | 2.5.303 (advisory's fix) |
| Microsoft.Bcl.Cryptography | src/ControlPlane.Tests/packages.lock.json:88 | 10.0.2 | patch | 10.0.16 (advisory's fix) |
| Microsoft.Bcl.Cryptography | src/ControlPlane/packages.lock.json:69 | 10.0.2 | patch | 10.0.16 (advisory's fix) |

## Package manager cross-checks

Direct dependencies `dotnet list package --outdated` or `go list -m -u` call outdated without a matching scan candidate: a blind spot of Renovate's.

No disagreements with the tools that ran.

## Coverage gaps

What the scan couldn't cover: files no adapter reads or that can't be parsed, and sources that couldn't be read. Nothing here is known to be up to date.

| Kind | Subject | Reason |
|---|---|---|
| unsupported source | infra/assets/cloud-init.yaml | cloud-init config that no scan adapter reads. |

## Inventory

237 dependencies: 84 outdated, 52 current, 0 unknown, 101 skipped (9 outdated by their advisories alone); 231 declared in a manifest, 6 resolved in a lock file (0 lock drift: the lock file resolves an older version than the repository declares; 6 added because an advisory concerns a package only a lock file or an indirect module has).

By ecosystem: apk 1, azure-bicep-resource 17, deb 10, docker 44, dotnet-version 1, github-releases 3, github-runners 13, github-tags 25, go 48, golang-version 1, nuget 73, pypi 1.

### Not looked up

An unknown lookup failed: whether the dependency is up to date is unknown. A skipped one wasn't attempted, for the reason given. One outdated from advisories wasn't looked up either: its candidates are the fixed versions its advisories name.

| Lookup | Dependency | Where | Current | Reason |
|---|---|---|---|---|
| skipped | apt-transport-https | .devcontainer/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | ca-certificates | .devcontainer/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | curl | .devcontainer/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | git | .devcontainer/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | gnupg | .devcontainer/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | jq | .devcontainer/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | lsb-release | .devcontainer/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | shellcheck | .devcontainer/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | unzip | .devcontainer/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | azure-cli | .devcontainer/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | git | proxy/Dockerfile | unknown | No version is pinned, so there is nothing to compare. |
| skipped | gcr.io/distroless/static-debian12 | proxy/Dockerfile:26 | nonroot | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/allowlist.yml:19 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/ci.yml:20 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/ci.yml:93 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/ci.yml:107 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/ci.yml:120 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/ci.yml:143 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/ci.yml:148 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/ci.yml:174 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/ci.yml:198 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/ci.yml:215 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/deploy.yml:23 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/images.yml:35 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | ubuntu | .github/workflows/release.yml:25 | latest | The declared value isn't a version, so it can't be compared. |
| skipped | github.com/Azure/azure-sdk-for-go/sdk/internal | proxy/go.mod:16 | v1.12.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/AzureAD/microsoft-authentication-library-for-go | proxy/go.mod:17 | v1.8.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/DataDog/datadog-go | proxy/go.mod:18 | v4.8.3+incompatible | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/MicahParks/jwkset | proxy/go.mod:19 | v0.11.3 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/Microsoft/go-winio | proxy/go.mod:20 | v0.6.2 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/apache/arrow-go/v18 | proxy/go.mod:21 | v18.7.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/armon/go-proxyproto | proxy/go.mod:22 | v0.1.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/beorn7/perks | proxy/go.mod:23 | v1.0.1 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/carlmjohnson/versioninfo | proxy/go.mod:24 | v0.22.5 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/cespare/xxhash/v2 | proxy/go.mod:25 | v2.3.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/goccy/go-json | proxy/go.mod:26 | v0.10.6 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/google/flatbuffers | proxy/go.mod:27 | v25.12.19+incompatible | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/google/uuid | proxy/go.mod:28 | v1.6.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/hashicorp/golang-lru | proxy/go.mod:29 | v1.0.2 | Not looked up: Renovate skips this kind of dependency by default. |
| outdated, from advisories | github.com/klauspost/compress | proxy/go.mod:30 | v1.19.2 | Not looked up in a registry: lock-file-only dependencies and indirect modules aren't. Its candidate is the fixed version its advisories name, which may not be the newest. |
| skipped | github.com/klauspost/cpuid/v2 | proxy/go.mod:31 | v2.4.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/kylelemons/godebug | proxy/go.mod:32 | v1.1.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/munnerz/goautoneg | proxy/go.mod:33 | v0.0.0-20191010083416-a7dc8b61c822 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/patrickmn/go-cache | proxy/go.mod:34 | v2.1.0+incompatible | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/pierrec/lz4/v4 | proxy/go.mod:35 | v4.1.28 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/pkg/browser | proxy/go.mod:36 | v0.0.0-20240102092130-5ac0b6a4141c | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/prometheus/client\_golang | proxy/go.mod:37 | v1.24.1 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/prometheus/client\_model | proxy/go.mod:38 | v0.6.2 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/prometheus/common | proxy/go.mod:39 | v0.70.1 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/prometheus/procfs | proxy/go.mod:40 | v0.21.1 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/rs/xid | proxy/go.mod:41 | v1.6.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/stretchr/objx | proxy/go.mod:42 | v0.5.3 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/stripe/goproxy | proxy/go.mod:43 | v0.0.0-20260826103935-0cd07c409a76 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | github.com/zeebo/xxh3 | proxy/go.mod:44 | v1.1.0 | Not looked up: Renovate skips this kind of dependency by default. |
| outdated, from advisories | golang.org/x/crypto | proxy/go.mod:45 | v0.55.0 | Not looked up in a registry: lock-file-only dependencies and indirect modules aren't. Its candidate is the fixed version its advisories name, which may not be the newest. |
| skipped | golang.org/x/exp | proxy/go.mod:46 | v0.0.0-20260813180055-c1d0aacb2297 | Not looked up: Renovate skips this kind of dependency by default. |
| outdated, from advisories | golang.org/x/net | proxy/go.mod:47 | v0.58.0 | Not looked up in a registry: lock-file-only dependencies and indirect modules aren't. Its candidate is the fixed version its advisories name, which may not be the newest. |
| skipped | golang.org/x/sync | proxy/go.mod:48 | v0.22.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | golang.org/x/sys | proxy/go.mod:49 | v0.47.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | golang.org/x/text | proxy/go.mod:50 | v0.41.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | golang.org/x/time | proxy/go.mod:51 | v0.15.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | google.golang.org/protobuf | proxy/go.mod:52 | v1.36.11 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | gopkg.in/urfave/cli.v1 | proxy/go.mod:53 | v1.20.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | gopkg.in/yaml.v2 | proxy/go.mod:54 | v2.4.0 | Not looked up: Renovate skips this kind of dependency by default. |
| skipped | Azure.Storage.Blobs | src/AppHost/AllowlistSeeder/AllowlistSeeder.csproj:10 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | xunit.runner.visualstudio | src/ControlPlane.Tests/ControlPlane.Tests.csproj:16 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | xunit | src/ControlPlane.Tests/ControlPlane.Tests.csproj:15 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | System.IdentityModel.Tokens.Jwt | src/ControlPlane.Tests/ControlPlane.Tests.csproj:14 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.NET.Test.Sdk | src/ControlPlane.Tests/ControlPlane.Tests.csproj:13 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.AspNetCore.Mvc.Testing | src/ControlPlane.Tests/ControlPlane.Tests.csproj:12 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | coverlet.collector | src/ControlPlane.Tests/ControlPlane.Tests.csproj:11 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Scalar.AspNetCore | src/ControlPlane/ControlPlane.csproj:21 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.OpenApi | src/ControlPlane/ControlPlane.csproj:20 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.AspNetCore.OpenApi | src/ControlPlane/ControlPlane.csproj:16 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.AspNetCore.Authentication.JwtBearer | src/ControlPlane/ControlPlane.csproj:15 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Azure.Storage.Blobs | src/ControlPlane/ControlPlane.csproj:14 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | xunit.runner.visualstudio | src/EgressProxy.Client.Tests/EgressProxy.Client.Tests.csproj:14 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | xunit | src/EgressProxy.Client.Tests/EgressProxy.Client.Tests.csproj:13 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.NET.Test.Sdk | src/EgressProxy.Client.Tests/EgressProxy.Client.Tests.csproj:12 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | coverlet.collector | src/EgressProxy.Client.Tests/EgressProxy.Client.Tests.csproj:11 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.Extensions.Http | src/EgressProxy.Client/EgressProxy.Client.csproj:12 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Azure.Identity | src/EgressProxy.Client/EgressProxy.Client.csproj:11 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | xunit.runner.visualstudio | src/Portal.Tests/Portal.Tests.csproj:15 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | xunit | src/Portal.Tests/Portal.Tests.csproj:14 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.NET.Test.Sdk | src/Portal.Tests/Portal.Tests.csproj:13 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.AspNetCore.Mvc.Testing | src/Portal.Tests/Portal.Tests.csproj:12 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | coverlet.collector | src/Portal.Tests/Portal.Tests.csproj:11 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Azure.ResourceManager.Network | src/Portal/Portal.csproj:22 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Azure.ResourceManager.Compute | src/Portal/Portal.csproj:21 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Azure.Monitor.Query | src/Portal/Portal.csproj:20 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Azure.Identity | src/Portal/Portal.csproj:19 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | xunit.runner.visualstudio | src/ServiceDefaults.Tests/ServiceDefaults.Tests.csproj:20 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | xunit | src/ServiceDefaults.Tests/ServiceDefaults.Tests.csproj:19 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.NET.Test.Sdk | src/ServiceDefaults.Tests/ServiceDefaults.Tests.csproj:18 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | coverlet.collector | src/ServiceDefaults.Tests/ServiceDefaults.Tests.csproj:17 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | OpenTelemetry.Instrumentation.Runtime | src/ServiceDefaults/ServiceDefaults.csproj:22 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | OpenTelemetry.Instrumentation.Http | src/ServiceDefaults/ServiceDefaults.csproj:21 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | OpenTelemetry.Instrumentation.AspNetCore | src/ServiceDefaults/ServiceDefaults.csproj:20 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | OpenTelemetry.Extensions.Hosting | src/ServiceDefaults/ServiceDefaults.csproj:19 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | OpenTelemetry.Exporter.OpenTelemetryProtocol | src/ServiceDefaults/ServiceDefaults.csproj:18 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.Extensions.ServiceDiscovery | src/ServiceDefaults/ServiceDefaults.csproj:17 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Microsoft.Extensions.Http.Resilience | src/ServiceDefaults/ServiceDefaults.csproj:16 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Azure.Monitor.OpenTelemetry.AspNetCore | src/ServiceDefaults/ServiceDefaults.csproj:15 | unknown | The declared value isn't a version, so it can't be compared. |
| skipped | Azure.Core | src/ServiceDefaults/ServiceDefaults.csproj:13 | unknown | The declared value isn't a version, so it can't be compared. |
| outdated, from advisories | Aspire.Dashboard.Sdk.linux-x64 | src/AppHost/packages.lock.json:5 | 13.5.4 | Not looked up in a registry: lock-file-only dependencies and indirect modules aren't. Its candidate is the fixed version its advisories name, which may not be the newest. |
| outdated, from advisories | Aspire.Hosting | src/AppHost/packages.lock.json:56 | 13.5.4 | Not looked up in a registry: lock-file-only dependencies and indirect modules aren't. Its candidate is the fixed version its advisories name, which may not be the newest. |
| outdated, from advisories | Aspire.Hosting.AppHost | src/AppHost/packages.lock.json:11 | 13.5.4 | Not looked up in a registry: lock-file-only dependencies and indirect modules aren't. Its candidate is the fixed version its advisories name, which may not be the newest. |
| outdated, from advisories | MessagePack | src/AppHost/packages.lock.json:210 | 2.5.302 | Not looked up in a registry: lock-file-only dependencies and indirect modules aren't. Its candidate is the fixed version its advisories name, which may not be the newest. |
| outdated, from advisories | Microsoft.Bcl.Cryptography | src/ControlPlane.Tests/packages.lock.json:88 | 10.0.2 | Not looked up in a registry: lock-file-only dependencies and indirect modules aren't. Its candidate is the fixed version its advisories name, which may not be the newest. |
| outdated, from advisories | Microsoft.Bcl.Cryptography | src/ControlPlane/packages.lock.json:69 | 10.0.2 | Not looked up in a registry: lock-file-only dependencies and indirect modules aren't. Its candidate is the fixed version its advisories name, which may not be the newest. |

### All dependencies

| Where | Dependency | Current | Origin | Ecosystem | Lookup | Candidates |
|---|---|---|---|---|---|---|
| .devcontainer/Dockerfile | apt-transport-https | unknown | declared | deb | skipped |  |
| .devcontainer/Dockerfile | azure-cli | unknown | declared | deb | skipped |  |
| .devcontainer/Dockerfile | ca-certificates | unknown | declared | deb | skipped |  |
| .devcontainer/Dockerfile | curl | unknown | declared | deb | skipped |  |
| .devcontainer/Dockerfile | git | unknown | declared | deb | skipped |  |
| .devcontainer/Dockerfile | gnupg | unknown | declared | deb | skipped |  |
| .devcontainer/Dockerfile | jq | unknown | declared | deb | skipped |  |
| .devcontainer/Dockerfile | lsb-release | unknown | declared | deb | skipped |  |
| .devcontainer/Dockerfile | shellcheck | unknown | declared | deb | skipped |  |
| .devcontainer/Dockerfile | unzip | unknown | declared | deb | skipped |  |
| .devcontainer/Dockerfile:1 | mcr.microsoft.com/devcontainers/dotnet | 2.2.3-10.0-noble | declared | docker | outdated | 2.3.5-10.0-noble, 3.0.1-10.0-noble |
| .devcontainer/Dockerfile:4 | Aspire.Cli | 13.5.4 | declared | nuget | outdated | 13.6.5, 17.0.1 |
| .devcontainer/devcontainer.json:13 | ghcr.io/devcontainers/features/docker-in-docker | 2 | declared | docker | outdated | 4 |
| .devcontainer/worktree/devcontainer.json:17 | ghcr.io/devcontainers/features/docker-in-docker | 2 | declared | docker | outdated | 4 |
| .github/workflows/allowlist.yml:19 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/allowlist.yml:21 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/allowlist.yml:56 | azure/login | v3.0.2 | declared | github-tags | outdated | v3.1.0 |
| .github/workflows/ci.yml:20 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/ci.yml:35 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/ci.yml:39 | dorny/paths-filter | v4.0.3 | declared | github-tags | current |  |
| .github/workflows/ci.yml:93 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/ci.yml:99 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/ci.yml:107 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/ci.yml:112 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/ci.yml:120 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/ci.yml:128 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/ci.yml:132 | actions/setup-go | v7 | declared | github-tags | outdated | v7 |
| .github/workflows/ci.yml:134 | go | 1.25 | declared | github-releases | outdated | 1.27 |
| .github/workflows/ci.yml:139 | github.com/rhysd/actionlint/cmd/actionlint | v1.7.12 | declared | go | current |  |
| .github/workflows/ci.yml:143 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/ci.yml:148 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/ci.yml:152 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/ci.yml:156 | actions/setup-go | v7 | declared | github-tags | outdated | v7 |
| .github/workflows/ci.yml:160 | go | 1.25 | declared | github-releases | outdated | 1.27 |
| .github/workflows/ci.yml:165 | golang.org/x/vuln/cmd/govulncheck | v1.7.0 | declared | go | outdated | v1.11.0 |
| .github/workflows/ci.yml:174 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/ci.yml:178 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/ci.yml:181 | actions/setup-dotnet | v6 | declared | github-tags | outdated | v6 |
| .github/workflows/ci.yml:183 | dotnet-sdk | 10.0.x | declared | dotnet-version | outdated | 11.0.x (held) |
| .github/workflows/ci.yml:198 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/ci.yml:202 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/ci.yml:215 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/ci.yml:219 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/deploy.yml:23 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/deploy.yml:25 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/deploy.yml:69 | azure/login | v3.0.2 | declared | github-tags | outdated | v3.1.0 |
| .github/workflows/images.yml:35 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/images.yml:56 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/images.yml:60 | docker/setup-qemu-action | v4.3.0 | declared | github-tags | outdated | v4.4.0 |
| .github/workflows/images.yml:61 | docker/setup-buildx-action | v4.3.0 | declared | github-tags | outdated | v4.4.1 |
| .github/workflows/images.yml:65 | docker/login-action | v4 | declared | github-tags | outdated | v4 |
| .github/workflows/images.yml:72 | docker/build-push-action | v7.4.0 | declared | github-tags | current |  |
| .github/workflows/release.yml:25 | ubuntu | latest | declared | github-runners | skipped |  |
| .github/workflows/release.yml:32 | actions/checkout | v7 | declared | github-tags | current |  |
| .github/workflows/release.yml:80 | actions/setup-go | v7 | declared | github-tags | outdated | v7 |
| .github/workflows/release.yml:86 | go | 1.25 | declared | github-releases | outdated | 1.27 |
| .github/workflows/release.yml:106 | actions/upload-artifact | v7 | declared | github-tags | outdated | v7 |
| .github/workflows/release.yml:114 | softprops/action-gh-release | v3.0.3 | declared | github-tags | outdated | v3.0.6 |
| Directory.Packages.props:14 | Azure.Core | 1.62.0 | declared | nuget | outdated | 1.65.0 |
| Directory.Packages.props:15 | Azure.Identity | 1.21.0 | declared | nuget | current |  |
| Directory.Packages.props:16 | Azure.Monitor.OpenTelemetry.AspNetCore | 1.6.0 | declared | nuget | current |  |
| Directory.Packages.props:20 | Azure.Monitor.Query | 1.7.1 | declared | nuget | current |  |
| Directory.Packages.props:21 | Azure.ResourceManager.Compute | 1.17.0 | declared | nuget | outdated | 1.19.0 |
| Directory.Packages.props:22 | Azure.ResourceManager.Network | 1.17.0 | declared | nuget | outdated | 1.18.0 |
| Directory.Packages.props:23 | Azure.Storage.Blobs | 12.29.2 | declared | nuget | outdated | 12.30.2 |
| Directory.Packages.props:24 | coverlet.collector | 10.0.1 | declared | nuget | outdated | 10.1.1 |
| Directory.Packages.props:25 | Microsoft.AspNetCore.Authentication.JwtBearer | 10.0.12 | declared | nuget | outdated | 10.0.16, 11.0.1 (held) |
| Directory.Packages.props:26 | Microsoft.AspNetCore.Mvc.Testing | 10.0.12 | declared | nuget | outdated | 10.0.16, 11.0.1 (held) |
| Directory.Packages.props:27 | Microsoft.AspNetCore.OpenApi | 10.0.12 | declared | nuget | outdated | 10.0.16, 11.0.1 (held) |
| Directory.Packages.props:28 | Microsoft.Extensions.Http | 10.0.12 | declared | nuget | outdated | 10.0.16, 11.0.1 (held) |
| Directory.Packages.props:29 | Microsoft.Extensions.Http.Resilience | 10.10.0 | declared | nuget | outdated | 10.11.1, 11.1.0 (held) |
| Directory.Packages.props:30 | Microsoft.Extensions.ServiceDiscovery | 10.10.0 | declared | nuget | outdated | 10.11.1, 11.1.0 (held) |
| Directory.Packages.props:31 | Microsoft.NET.Test.Sdk | 18.10.1 | declared | nuget | outdated | 18.10.2, 18.13.0 |
| Directory.Packages.props:34 | Microsoft.OpenApi | 2.12.2 | declared | nuget | outdated | 2.13.1, 3.11.1 (held) |
| Directory.Packages.props:35 | OpenTelemetry.Exporter.OpenTelemetryProtocol | 1.19.1 | declared | nuget | outdated | 1.21.0 |
| Directory.Packages.props:36 | OpenTelemetry.Extensions.Hosting | 1.19.1 | declared | nuget | outdated | 1.21.0 |
| Directory.Packages.props:37 | OpenTelemetry.Instrumentation.AspNetCore | 1.19.0 | declared | nuget | outdated | 1.21.0 |
| Directory.Packages.props:38 | OpenTelemetry.Instrumentation.Http | 1.19.0 | declared | nuget | outdated | 1.21.0 |
| Directory.Packages.props:39 | OpenTelemetry.Instrumentation.Runtime | 1.19.0 | declared | nuget | outdated | 1.21.0 |
| Directory.Packages.props:40 | Scalar.AspNetCore | 2.17.9 | declared | nuget | outdated | 2.17.14, 2.21.0, 3.5.0 |
| Directory.Packages.props:41 | System.IdentityModel.Tokens.Jwt | 8.23.0 | declared | nuget | outdated | 8.25.0 |
| Directory.Packages.props:42 | xunit | 2.9.3 | declared | nuget | current |  |
| Directory.Packages.props:43 | xunit.runner.visualstudio | 4.0.0 | declared | nuget | outdated | 4.0.2 |
| infra/bootstrap.bicep:44 | avm/res/resources/resource-group | 0.4.4 | declared | docker | current |  |
| infra/bootstrap.bicep:62 | avm/res/storage/storage-account | 0.33.1 | declared | docker | outdated | 0.33.4 |
| infra/bootstrap.bicep:119 | avm/res/container-registry/registry | 0.13.1 | declared | docker | outdated | 0.13.3 |
| infra/main.bicep:147 | Microsoft.Resources/resourceGroups | 2024-03-01 | declared | azure-bicep-resource | outdated | 2024-07-01 |
| infra/main.bicep:151 | avm/res/resources/resource-group | 0.4.4 | declared | docker | current |  |
| infra/main.bicep:166 | avm/res/resources/resource-group | 0.4.4 | declared | docker | current |  |
| infra/main.bicep:326 | avm/res/network/private-dns-zone | 0.8.1 | declared | docker | current |  |
| infra/modules/hub-identity.bicep:22 | avm/res/managed-identity/user-assigned-identity | 0.6.0 | declared | docker | current |  |
| infra/modules/hub.bicep:122 | Microsoft.ContainerRegistry/registries | 2023-07-01 | declared | azure-bicep-resource | current |  |
| infra/modules/hub.bicep:129 | Microsoft.Storage/storageAccounts | 2023-05-01 | declared | azure-bicep-resource | current |  |
| infra/modules/hub.bicep:172 | avm/res/network/network-security-group | 0.5.3 | declared | docker | outdated | 0.5.4 |
| infra/modules/hub.bicep:181 | avm/res/network/virtual-network | 0.10.2 | declared | docker | current |  |
| infra/modules/hub.bicep:253 | Microsoft.Authorization/roleAssignments | 2022-04-01 | declared | azure-bicep-resource | current |  |
| infra/modules/hub.bicep:265 | Microsoft.Authorization/roleAssignments | 2022-04-01 | declared | azure-bicep-resource | current |  |
| infra/modules/hub.bicep:288 | avm/ptn/authorization/resource-role-assignment | 0.1.2 | declared | docker | current |  |
| infra/modules/hub.bicep:300 | avm/ptn/authorization/resource-role-assignment | 0.1.2 | declared | docker | current |  |
| infra/modules/hub.bicep:312 | avm/res/network/public-ip-prefix | 0.8.0 | declared | docker | current |  |
| infra/modules/hub.bicep:327 | Microsoft.Network/loadBalancers | 2024-05-01 | declared | azure-bicep-resource | outdated | 2024-10-01 |
| infra/modules/hub.bicep:396 | avm/res/storage/storage-account | 0.33.1 | declared | docker | outdated | 0.33.4 |
| infra/modules/hub.bicep:494 | avm/res/compute/virtual-machine-scale-set | 0.11.1 | declared | docker | outdated | 0.11.2, 0.12.0 |
| infra/modules/mgmt-identity.bicep:21 | avm/res/managed-identity/user-assigned-identity | 0.6.0 | declared | docker | current |  |
| infra/modules/mgmt-identity.bicep:35 | avm/res/managed-identity/user-assigned-identity | 0.6.0 | declared | docker | current |  |
| infra/modules/mgmt-identity.bicep:49 | avm/res/managed-identity/user-assigned-identity | 0.6.0 | declared | docker | current |  |
| infra/modules/mgmt.bicep:358 | avm/res/network/network-security-group | 0.5.3 | declared | docker | outdated | 0.5.4 |
| infra/modules/mgmt.bicep:367 | avm/res/network/virtual-network | 0.10.2 | declared | docker | current |  |
| infra/modules/mgmt.bicep:387 | avm/res/insights/component | 0.8.0 | declared | docker | current |  |
| infra/modules/mgmt.bicep:400 | avm/res/app/managed-environment | 0.16.0 | declared | docker | outdated | 0.17.1 |
| infra/modules/mgmt.bicep:434 | Microsoft.App/managedEnvironments | 2024-03-01 | declared | azure-bicep-resource | current |  |
| infra/modules/mgmt.bicep:441 | Microsoft.Insights/diagnosticSettings | 2021-05-01-preview | declared | azure-bicep-resource | current |  |
| infra/modules/mgmt.bicep:478 | avm/res/app/container-app | 0.23.0 | declared | docker | outdated | 0.23.1 |
| infra/modules/mgmt.bicep:582 | avm/res/app/container-app | 0.23.0 | declared | docker | outdated | 0.23.1 |
| infra/modules/mgmt.bicep:717 | Microsoft.App/containerApps/authConfigs | 2024-03-01 | declared | azure-bicep-resource | current |  |
| infra/modules/observability.bicep:47 | avm/res/operational-insights/workspace | 0.16.1 | declared | docker | outdated | 0.16.2 |
| infra/modules/observability.bicep:75 | Microsoft.OperationalInsights/workspaces/tables | 2023-09-01 | declared | azure-bicep-resource | current |  |
| infra/modules/observability.bicep:109 | avm/res/insights/data-collection-rule | 0.11.0 | declared | docker | current |  |
| infra/modules/observability.bicep:175 | Microsoft.Compute/virtualMachineScaleSets | 2024-11-01 | declared | azure-bicep-resource | current |  |
| infra/modules/observability.bicep:179 | Microsoft.Compute/virtualMachineScaleSets/extensions | 2024-11-01 | declared | azure-bicep-resource | current |  |
| infra/modules/observability.bicep:200 | Microsoft.Insights/dataCollectionRuleAssociations | 2022-06-01 | declared | azure-bicep-resource | current |  |
| infra/modules/peering.bicep:10 | Microsoft.Network/virtualNetworks | 2025-01-01 | declared | azure-bicep-resource | outdated | 2025-05-01 |
| infra/modules/peering.bicep:14 | Microsoft.Network/virtualNetworks/virtualNetworkPeerings | 2025-01-01 | declared | azure-bicep-resource | outdated | 2025-05-01 |
| infra/modules/spoke-identity.bicep:15 | avm/res/managed-identity/user-assigned-identity | 0.6.0 | declared | docker | current |  |
| infra/modules/spoke-identity.bicep:34 | avm/res/managed-identity/user-assigned-identity | 0.6.0 | declared | docker | current |  |
| infra/modules/spoke.bicep:244 | avm/res/network/network-security-group | 0.5.3 | declared | docker | outdated | 0.5.4 |
| infra/modules/spoke.bicep:253 | avm/res/network/virtual-network | 0.10.2 | declared | docker | current |  |
| infra/modules/spoke.bicep:273 | avm/res/insights/component | 0.8.0 | declared | docker | current |  |
| infra/modules/spoke.bicep:284 | avm/res/app/managed-environment | 0.16.0 | declared | docker | outdated | 0.17.1 |
| infra/modules/spoke.bicep:318 | Microsoft.App/managedEnvironments | 2024-03-01 | declared | azure-bicep-resource | current |  |
| infra/modules/spoke.bicep:325 | Microsoft.Insights/diagnosticSettings | 2021-05-01-preview | declared | azure-bicep-resource | current |  |
| infra/modules/spoke.bicep:342 | avm/res/app/container-app | 0.23.0 | declared | docker | outdated | 0.23.1 |
| mock-idp/Dockerfile:1 | python | 3.12-alpine | declared | docker | outdated | 3.15-alpine |
| mock-idp/Dockerfile:2 | PyJWT | 2.15.0 | declared | pypi | outdated | 2.15.1 |
| proxy/Dockerfile | git | unknown | declared | apk | skipped |  |
| proxy/Dockerfile:5 | docker.io/library/golang | 1.25-alpine | declared | docker | outdated | 1.27-alpine |
| proxy/Dockerfile:26 | gcr.io/distroless/static-debian12 | nonroot | declared | docker | skipped |  |
| proxy/go.mod:3 | go | 1.25.14 | declared | golang-version | outdated | 1.27.5 |
| proxy/go.mod:6 | github.com/Azure/azure-sdk-for-go/sdk/azcore | v1.23.1 | declared | go | outdated | v1.23.3, v1.24.1 |
| proxy/go.mod:7 | github.com/Azure/azure-sdk-for-go/sdk/azidentity | v1.14.1 | declared | go | outdated | v1.15.0 |
| proxy/go.mod:8 | github.com/Azure/azure-sdk-for-go/sdk/storage/azblob | v1.8.1 | declared | go | outdated | v1.8.4 |
| proxy/go.mod:9 | github.com/MicahParks/keyfunc/v3 | v3.8.2 | declared | go | outdated | v3.9.2 |
| proxy/go.mod:10 | github.com/golang-jwt/jwt/v5 | v5.3.1 | declared | go | outdated | v5.4.0 |
| proxy/go.mod:11 | github.com/sirupsen/logrus | v1.10.2 | declared | go | current |  |
| proxy/go.mod:12 | github.com/stripe/smokescreen | v0.1.0 | declared | go | outdated | v0.2.0, v1.0.1 |
| proxy/go.mod:16 | github.com/Azure/azure-sdk-for-go/sdk/internal | v1.12.0 | declared | go | skipped |  |
| proxy/go.mod:17 | github.com/AzureAD/microsoft-authentication-library-for-go | v1.8.0 | declared | go | skipped |  |
| proxy/go.mod:18 | github.com/DataDog/datadog-go | v4.8.3+incompatible | declared | go | skipped |  |
| proxy/go.mod:19 | github.com/MicahParks/jwkset | v0.11.3 | declared | go | skipped |  |
| proxy/go.mod:20 | github.com/Microsoft/go-winio | v0.6.2 | declared | go | skipped |  |
| proxy/go.mod:21 | github.com/apache/arrow-go/v18 | v18.7.0 | declared | go | skipped |  |
| proxy/go.mod:22 | github.com/armon/go-proxyproto | v0.1.0 | declared | go | skipped |  |
| proxy/go.mod:23 | github.com/beorn7/perks | v1.0.1 | declared | go | skipped |  |
| proxy/go.mod:24 | github.com/carlmjohnson/versioninfo | v0.22.5 | declared | go | skipped |  |
| proxy/go.mod:25 | github.com/cespare/xxhash/v2 | v2.3.0 | declared | go | skipped |  |
| proxy/go.mod:26 | github.com/goccy/go-json | v0.10.6 | declared | go | skipped |  |
| proxy/go.mod:27 | github.com/google/flatbuffers | v25.12.19+incompatible | declared | go | skipped |  |
| proxy/go.mod:28 | github.com/google/uuid | v1.6.0 | declared | go | skipped |  |
| proxy/go.mod:29 | github.com/hashicorp/golang-lru | v1.0.2 | declared | go | skipped |  |
| proxy/go.mod:30 | github.com/klauspost/compress | v1.19.2 | declared | go | outdated, from advisories | v1.20.2 (advisory's fix) |
| proxy/go.mod:31 | github.com/klauspost/cpuid/v2 | v2.4.0 | declared | go | skipped |  |
| proxy/go.mod:32 | github.com/kylelemons/godebug | v1.1.0 | declared | go | skipped |  |
| proxy/go.mod:33 | github.com/munnerz/goautoneg | v0.0.0-20191010083416-a7dc8b61c822 | declared | go | skipped |  |
| proxy/go.mod:34 | github.com/patrickmn/go-cache | v2.1.0+incompatible | declared | go | skipped |  |
| proxy/go.mod:35 | github.com/pierrec/lz4/v4 | v4.1.28 | declared | go | skipped |  |
| proxy/go.mod:36 | github.com/pkg/browser | v0.0.0-20240102092130-5ac0b6a4141c | declared | go | skipped |  |
| proxy/go.mod:37 | github.com/prometheus/client\_golang | v1.24.1 | declared | go | skipped |  |
| proxy/go.mod:38 | github.com/prometheus/client\_model | v0.6.2 | declared | go | skipped |  |
| proxy/go.mod:39 | github.com/prometheus/common | v0.70.1 | declared | go | skipped |  |
| proxy/go.mod:40 | github.com/prometheus/procfs | v0.21.1 | declared | go | skipped |  |
| proxy/go.mod:41 | github.com/rs/xid | v1.6.0 | declared | go | skipped |  |
| proxy/go.mod:42 | github.com/stretchr/objx | v0.5.3 | declared | go | skipped |  |
| proxy/go.mod:43 | github.com/stripe/goproxy | v0.0.0-20260826103935-0cd07c409a76 | declared | go | skipped |  |
| proxy/go.mod:44 | github.com/zeebo/xxh3 | v1.1.0 | declared | go | skipped |  |
| proxy/go.mod:45 | golang.org/x/crypto | v0.55.0 | declared | go | outdated, from advisories | v0.58.1-0.20261009181718-2f1f834330b2 (advisory's fix) |
| proxy/go.mod:46 | golang.org/x/exp | v0.0.0-20260813180055-c1d0aacb2297 | declared | go | skipped |  |
| proxy/go.mod:47 | golang.org/x/net | v0.58.0 | declared | go | outdated, from advisories | v0.64.0 (advisory's fix) |
| proxy/go.mod:48 | golang.org/x/sync | v0.22.0 | declared | go | skipped |  |
| proxy/go.mod:49 | golang.org/x/sys | v0.47.0 | declared | go | skipped |  |
| proxy/go.mod:50 | golang.org/x/text | v0.41.0 | declared | go | skipped |  |
| proxy/go.mod:51 | golang.org/x/time | v0.15.0 | declared | go | skipped |  |
| proxy/go.mod:52 | google.golang.org/protobuf | v1.36.11 | declared | go | skipped |  |
| proxy/go.mod:53 | gopkg.in/urfave/cli.v1 | v1.20.0 | declared | go | skipped |  |
| proxy/go.mod:54 | gopkg.in/yaml.v2 | v2.4.0 | declared | go | skipped |  |
| src/AppHost/AllowlistSeeder/AllowlistSeeder.csproj:10 | Azure.Storage.Blobs | unknown | declared | nuget | skipped |  |
| src/AppHost/AppHost.csproj:1 | Aspire.AppHost.Sdk | 13.5.4 | declared | nuget | outdated | 13.6.5, 17.0.1 |
| src/AppHost/packages.lock.json:5 | Aspire.Dashboard.Sdk.linux-x64 | 13.5.4 | locked, added for an advisory | nuget | outdated, from advisories | 13.6.5 (advisory's fix) |
| src/AppHost/packages.lock.json:11 | Aspire.Hosting.AppHost | 13.5.4 | locked, added for an advisory | nuget | outdated, from advisories | 13.6.5 (advisory's fix) |
| src/AppHost/packages.lock.json:56 | Aspire.Hosting | 13.5.4 | locked, added for an advisory | nuget | outdated, from advisories | 13.6.5 (advisory's fix) |
| src/AppHost/packages.lock.json:210 | MessagePack | 2.5.302 | locked, added for an advisory | nuget | outdated, from advisories | 2.5.303 (advisory's fix) |
| src/ControlPlane.Tests/ControlPlane.Tests.csproj:11 | coverlet.collector | unknown | declared | nuget | skipped |  |
| src/ControlPlane.Tests/ControlPlane.Tests.csproj:12 | Microsoft.AspNetCore.Mvc.Testing | unknown | declared | nuget | skipped |  |
| src/ControlPlane.Tests/ControlPlane.Tests.csproj:13 | Microsoft.NET.Test.Sdk | unknown | declared | nuget | skipped |  |
| src/ControlPlane.Tests/ControlPlane.Tests.csproj:14 | System.IdentityModel.Tokens.Jwt | unknown | declared | nuget | skipped |  |
| src/ControlPlane.Tests/ControlPlane.Tests.csproj:15 | xunit | unknown | declared | nuget | skipped |  |
| src/ControlPlane.Tests/ControlPlane.Tests.csproj:16 | xunit.runner.visualstudio | unknown | declared | nuget | skipped |  |
| src/ControlPlane.Tests/packages.lock.json:88 | Microsoft.Bcl.Cryptography | 10.0.2 | locked, added for an advisory | nuget | outdated, from advisories | 10.0.16 (advisory's fix) |
| src/ControlPlane/ControlPlane.csproj:14 | Azure.Storage.Blobs | unknown | declared | nuget | skipped |  |
| src/ControlPlane/ControlPlane.csproj:15 | Microsoft.AspNetCore.Authentication.JwtBearer | unknown | declared | nuget | skipped |  |
| src/ControlPlane/ControlPlane.csproj:16 | Microsoft.AspNetCore.OpenApi | unknown | declared | nuget | skipped |  |
| src/ControlPlane/ControlPlane.csproj:20 | Microsoft.OpenApi | unknown | declared | nuget | skipped |  |
| src/ControlPlane/ControlPlane.csproj:21 | Scalar.AspNetCore | unknown | declared | nuget | skipped |  |
| src/ControlPlane/Dockerfile:1 | mcr.microsoft.com/dotnet/sdk | 10.0 | declared | docker | outdated | 11.0 (held) |
| src/ControlPlane/Dockerfile:16 | mcr.microsoft.com/dotnet/aspnet | 10.0 | declared | docker | outdated | 11.0 (held) |
| src/ControlPlane/packages.lock.json:69 | Microsoft.Bcl.Cryptography | 10.0.2 | locked, added for an advisory | nuget | outdated, from advisories | 10.0.16 (advisory's fix) |
| src/EgressProxy.Client.Tests/EgressProxy.Client.Tests.csproj:11 | coverlet.collector | unknown | declared | nuget | skipped |  |
| src/EgressProxy.Client.Tests/EgressProxy.Client.Tests.csproj:12 | Microsoft.NET.Test.Sdk | unknown | declared | nuget | skipped |  |
| src/EgressProxy.Client.Tests/EgressProxy.Client.Tests.csproj:13 | xunit | unknown | declared | nuget | skipped |  |
| src/EgressProxy.Client.Tests/EgressProxy.Client.Tests.csproj:14 | xunit.runner.visualstudio | unknown | declared | nuget | skipped |  |
| src/EgressProxy.Client/EgressProxy.Client.csproj:11 | Azure.Identity | unknown | declared | nuget | skipped |  |
| src/EgressProxy.Client/EgressProxy.Client.csproj:12 | Microsoft.Extensions.Http | unknown | declared | nuget | skipped |  |
| src/Portal.Tests/Portal.Tests.csproj:11 | coverlet.collector | unknown | declared | nuget | skipped |  |
| src/Portal.Tests/Portal.Tests.csproj:12 | Microsoft.AspNetCore.Mvc.Testing | unknown | declared | nuget | skipped |  |
| src/Portal.Tests/Portal.Tests.csproj:13 | Microsoft.NET.Test.Sdk | unknown | declared | nuget | skipped |  |
| src/Portal.Tests/Portal.Tests.csproj:14 | xunit | unknown | declared | nuget | skipped |  |
| src/Portal.Tests/Portal.Tests.csproj:15 | xunit.runner.visualstudio | unknown | declared | nuget | skipped |  |
| src/Portal/Dockerfile:1 | mcr.microsoft.com/dotnet/sdk | 10.0 | declared | docker | outdated | 11.0 (held) |
| src/Portal/Dockerfile:16 | mcr.microsoft.com/dotnet/aspnet | 10.0 | declared | docker | outdated | 11.0 (held) |
| src/Portal/Portal.csproj:19 | Azure.Identity | unknown | declared | nuget | skipped |  |
| src/Portal/Portal.csproj:20 | Azure.Monitor.Query | unknown | declared | nuget | skipped |  |
| src/Portal/Portal.csproj:21 | Azure.ResourceManager.Compute | unknown | declared | nuget | skipped |  |
| src/Portal/Portal.csproj:22 | Azure.ResourceManager.Network | unknown | declared | nuget | skipped |  |
| src/SampleApp/Dockerfile:1 | mcr.microsoft.com/dotnet/sdk | 10.0 | declared | docker | outdated | 11.0 (held) |
| src/SampleApp/Dockerfile:17 | mcr.microsoft.com/dotnet/aspnet | 10.0 | declared | docker | outdated | 11.0 (held) |
| src/ServiceDefaults.Tests/ServiceDefaults.Tests.csproj:17 | coverlet.collector | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults.Tests/ServiceDefaults.Tests.csproj:18 | Microsoft.NET.Test.Sdk | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults.Tests/ServiceDefaults.Tests.csproj:19 | xunit | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults.Tests/ServiceDefaults.Tests.csproj:20 | xunit.runner.visualstudio | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults/ServiceDefaults.csproj:13 | Azure.Core | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults/ServiceDefaults.csproj:15 | Azure.Monitor.OpenTelemetry.AspNetCore | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults/ServiceDefaults.csproj:16 | Microsoft.Extensions.Http.Resilience | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults/ServiceDefaults.csproj:17 | Microsoft.Extensions.ServiceDiscovery | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults/ServiceDefaults.csproj:18 | OpenTelemetry.Exporter.OpenTelemetryProtocol | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults/ServiceDefaults.csproj:19 | OpenTelemetry.Extensions.Hosting | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults/ServiceDefaults.csproj:20 | OpenTelemetry.Instrumentation.AspNetCore | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults/ServiceDefaults.csproj:21 | OpenTelemetry.Instrumentation.Http | unknown | declared | nuget | skipped |  |
| src/ServiceDefaults/ServiceDefaults.csproj:22 | OpenTelemetry.Instrumentation.Runtime | unknown | declared | nuget | skipped |  |

## Tools

| Tool | Version | Image or source | Read at |
|---|---|---|---|
| renovate | 44.264.1 | docker.io/renovate/renovate:44.264.1@sha256:35777dd4aa87beee05ba64c7728a2c5e3c70687fdb654909710bac93c697efd1 |  |
| dotnet | 10.0 | mcr.microsoft.com/dotnet/sdk:10.0@sha256:8c6edfb26c85153f236d26efebd9ad349aec403583f343f201ee67838b23658d |  |
| go | 1.27 | docker.io/library/golang:1.27-alpine@sha256:70bd7ddea8b6cbe5d6943cde279d6b67feb10cc924fb9100d1d8757c1575b280 |  |
| osv-scanner | 2.7.1 | ghcr.io/google/osv-scanner:v2.7.1@sha256:a70ffffc2bfd33482953e5d6b64c6fcdb30239717a07b0f0d3ab2859ce3e4cde |  |
| govulncheck | v1.8.0 | docker.io/library/golang:1.27-alpine@sha256:70bd7ddea8b6cbe5d6943cde279d6b67feb10cc924fb9100d1d8757c1575b280 |  |
| go toolchain for govulncheck (proxy/go.mod, linux/amd64, linux/arm64) | go1.25.14 |  |  |
| govulncheck database `https://vuln.go.dev` | 2026-12-11T21:51:05Z |  |  |
| endoflife.date | v1 | `https://endoflife.date/api/v1/products/dotnet` | 2026-12-13T07:14:00+00:00 |
| endoflife.date | v1 | `https://endoflife.date/api/v1/products/python` | 2026-12-13T07:14:00+00:00 |
| endoflife.date | v1 | `https://endoflife.date/api/v1/products/go` | 2026-12-13T07:14:00+00:00 |
| endoflife.date | v1 | `https://endoflife.date/api/v1/products/debian` | 2026-12-13T07:14:00+00:00 |
| endoflife.date | v1 | `https://endoflife.date/api/v1/products/ubuntu` | 2026-12-13T07:14:00+00:00 |
