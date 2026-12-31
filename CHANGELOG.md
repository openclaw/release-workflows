# Changelog

## Unreleased

- Skip the Crabbox snapshot for matching content edits to both existing Crabbox skill copies, with other edits limited to qualifying documentation. The required identity and Apple Silicon checks still run.
- Recover signed-tag source releases without counting previous tag-push runs of the same publisher as independent CI. Branch checks and required contexts still gate publication.
- Skip the Crabbox release snapshot for a verified standalone content edit to the repository-local Auto Review forwarding file. The required check still verifies the merge checkout and Apple Silicon runner.

## 1.15.0 - 2026-12-24

**Highlights:** Both app workflows now support Sparkle 2.11.1, and Swift command-line tools can opt into Apple Silicon–only releases. Existing defaults stay the same.

- Both Sparkle app workflows accept checksum-pinned 2.11.1 tools alongside 2.10.0 and 2.10.1. The default remains 2.10.0.
- Swift CLI callers can opt into arm64-only macOS releases with two independent native verifiers using `macos-arm64-only: true`.

## 1.14.0 - 2026-12-22

**Highlights:** Readable release notes in Sparkle update windows, an opt-in dual-signature release workflow for Peekaboo, patched Node 26 for Electron builds, and smaller Go release archives.

- Point Sparkle update entries at the published `RELEASE-NOTES.md` asset so update windows show readable release notes instead of the GitHub release page.
- Add the opt-in `release-sparkle-app-v2.yml` workflow for stable Peekaboo releases, which binds the published files to a manifest signed with both ML-DSA-87 and P-384 and checks both signatures before publication; existing `release-sparkle-app.yml` callers are unchanged.
- Use Node 26.15.1 for workflow validation, native keychain CI and the default Electron build runtime. Callers can still override `node-version`.
- Reduce final Go CLI release archive sizes with maximum gzip and ZIP compression while preserving signed binary bytes, archive members, and package formats.

## 1.13.1 - 2026-12-08

**Highlights:** Restore baseline Linux amd64 compatibility for split CGO releases.

- Restore baseline Linux amd64 compatibility for split CGO releases by pinning the build and independent rebuild to Ubuntu 24.04 and rejecting newer ELF ISA requirements before artifact upload; thanks @Tosko4.

## 1.13.0 - 2026-12-05

**Highlights:** Checksum-pinned Sparkle 2.10.1 signing tools, opt-in current-signer authorization for source releases, frozen SSH tag objects for Go releases, and stricter draft resumption.

- Accept checksum-pinned Sparkle 2.10.1 signing tools alongside 2.10.0 so Sparkle apps can adopt its NFC-path install and release-notes-link fixes; the `sparkle-version` default stays 2.10.0.
- Discover source-release CI across the complete check-suite history, preserving older eligible runs and unknown checks when a commit exceeds GitHub's 1,000-suite REST window.
- Pin CI actionlint to the upstream ShellCheck stdin deadlock fix, verifying the installed version before use and retaining integrated diagnostics.
- Skip the protected Crabbox release snapshot only for verified regular documentation-only merge changes; preserve full builds for uncertain comparisons and all build inputs.
- Clarify explicit allowlisted SSH key selection for version and compatibility release tags.
- Require SSH signature armor when Go releases require signed tags, and bind publication to the exact annotated tag object frozen by creation or reuse.
- Resume source and npm GitHub-release drafts by their existing IDs; reject ambiguous releases and propagate listing failures before further writes.
- Add opt-in current signer authorization to source releases: reverify the frozen SSH tag against protected default-branch policy immediately before every release write, while preserving exact-byte public release replay.

## 1.12.1 - 2026-10-23

**Highlights:** Security-patched Node runtimes and refreshed Go snapshot CI.

- Pin Node runtime defaults and verification jobs to security-patched releases and update snapshot CI to Go 1.27.3; thanks @joshavant.

## 1.12.0 - 2026-10-20

**Highlights:** Verified generated source assets, more resilient artifact transfers, and keyless ClawSweeper dispatch.

- Support one caller-generated source release asset, optionally consuming a qualified same-run artifact, through the existing read-only build, immutable artifact transport and independent checksum verification. Preserve source-only defaults and leave package qualification and Homebrew activation with callers; thanks @vincentkoc.
- Update Node setup to v7.1.0, artifact upload/download to v7.0.2/v8.0.2, and the GoReleaser action to v7.3.0; retain immutable pins and gain artifact rate-limit retries and current transitive fixes.
- Remove target-side App credentials from ClawSweeper dispatch; use OIDC intake with independent webhook delivery and retryable transient failures.

## 1.11.8 - 2026-10-18

- Trust only the exact Swift CLI Linux container checkout before dependency preparation so Git ownership checks do not block the release lockfile check.

## 1.11.7 - 2026-10-18

- Move all macOS release builds, signing, CI, and independent verification to the GA `xcode-27` runners; verify x86_64 with Rosetta, preserve caller deployment targets and legacy v1 runner inputs, and keep Sparkle's three attestations distinct by verifier identity.

## 1.11.6 - 2026-10-16

- Add Swift CLI dry runs that sign, notarize, and independently verify current protected main without release writes, with optional helper dylib, Linux archive, and resource bundles; support macOS-only signed-tag callers and configurable macOS verification hosts.

## 1.11.5 - 2026-10-16

- Preflight npm trusted-publisher exchange before publishing any package, with package-specific recovery instructions for expired trust records, and document the 2-day unused-record expiry.
- Retry Sparkle and Electron `stapler validate` only on transient Apple ticket-lookup network errors, with bounded backoff; other validation failures still fail immediately.
- Require fleet-signed tags for this repository's releases and verify them against the checked-in release-key allowlist.

## 1.11.4 - 2026-10-12

- Preserve repeated historical Sparkle appcast build numbers while requiring every new release to exceed all published builds and use a new version.
- Accept zippered macOS/Mac Catalyst libraries in Sparkle deployment checks and Swift runtime audits while requiring a valid macOS minimum in every slice.

## 1.11.3 - 2026-10-12

- Add the approval-gated `sparkle-app` release archetype with signed and notarized app/DMG/CLI assets, preserved and independently verified Downloader entitlements, early rejection of signed-feed requirements, Sparkle appcasts, three-runner verification, optional npm/Homebrew handoffs, dry runs, and appcast closeout PRs.

- Preserve existing unprefixed source-catalog tags and project-branded release titles with optional `tag-prefix` and `release-name` inputs; require `v` tags for Go proxy releases.

- Allow source-only releases to build and test on a selected GitHub-hosted runner, including macOS-only SwiftPM libraries.

## 1.11.2 - 2026-10-12

- Preserve npm pack lifecycle scripts and their output without treating script logs as JSON; validate tarballs against the frozen package plan.

## 1.11.1 - 2026-10-12

- Make npm and source dry-run dispatches prove the current protected branch commit when the requested version already has a release tag, without reading or changing that tag.
- Add tag-push entrypoints and full no-publish Go CLI rehearsals, retaining signed verification artifacts without tags, drafts, tap updates, or closeout PRs.

## 1.11.0 - 2026-10-11

- Add npm and source-only release archetypes with protected frozen sources, no-publish dry runs, independent payload verification, exact-byte publication, OIDC npm provenance, and verified optional Homebrew handoff.
- Document and automate this repository’s source release and signed `v1` compatibility-tag update.

- Upload Swift and Electron draft assets to the release upload URL so an older draft with the same tag does not receive them; thanks @SebTardif.

## 1.10.1 - 2026-09-23

**Highlights:** Swift and Electron releases reject checksum filenames that would overwrite release assets, with stronger publication checks and refreshed toolchains.

- Reject Swift and Electron checksum filenames that collide with release controls or archives, preserving payload bytes instead of overwriting them during manifest generation.
- Recheck frozen tag targets before Swift and Electron publication, and reject Electron drafts retagged to another version.
- Include external commit statuses in the Electron release CI gate so passing Actions checks cannot hide failed or pending CI, and successful status-only CI can release.
- Refresh Electron build defaults to pnpm 11.27.1 and GoReleaser 2.18.2, and pin the Swift 6.4.0 Linux image on the existing Noble base.

## 1.10.0 - 2026-09-14

**Highlights:** Electron releases now sign frozen build artifacts without running caller scripts beside Apple credentials; Go CLI archives preserve every command.

- Sign and notarize Electron macOS apps from frozen unsigned artifacts without running caller build or packaging scripts in the credentialed job; thanks @SebTardif.
- Assemble Go CLI platform archives from all command build directories, preserving signed bytes and rejecting colliding member names.

## 1.9.0 - 2026-09-13

**Highlights:** Swift/Electron releases now require protected branches and real annotated tags, release notes are preserved exactly (CRLF, fenced headings), and keychain cleanup is reliable.

- Require protected branches for Swift/Electron releases and fail on missing annotated-tag objects instead of falling back to the current branch head.
- Preserve exact Swift/Electron release notes, including CRLF, and ignore headings inside fenced code or HTML comments when selecting the dated release section.
- Keep later release headings visible after literal HTML-comment markers in inline code or escaped Markdown across all three archetypes.
- Restore Go/Electron keychain search lists captured before creation, clean up failed imports without step outputs, and attempt keychain deletion even when restoration fails.
- Resolve the Electron draft repository explicitly without checking out caller source, and validate the draft ID before handing it to publication.
- Keep independent CI failures in the release gate when their Actions run ID merely starts with the current release run ID.
- Update the Electron release default and example caller to pnpm 11.27.0, retaining pnpm 11 compatibility.
- Pin the Swift 6.3.3 Linux image by digest and make validation CI select its Node/Go toolchains explicitly, with bounded jobs and cancellation of superseded pull-request runs.

## 1.8.2 - 2026-09-07

**Highlights:** Homebrew handoffs now accept formulas that preserve signed binaries with literal `skip_clean` paths.

- Fix Go CLI Homebrew handoffs rejecting literal `skip_clean` paths after a successful tap update; retain strict formula hash checks and verify the clawdex 0.2.2 regression against both architecture attestations and published assets.

## 1.8.1 - 2026-09-07

**Highlights:** Electron releases pick up current GoReleaser fixes and pnpm 11 maintenance without changing the package-manager major version.

- Update Electron build defaults to GoReleaser 2.18.1 and pnpm 11.26.0, with pnpm/action-setup 6.1.0 pinned by commit.
- Bring the Homebrew preflight integration check onto the same checkout v7 and github-script v9 pins as the release workflows.

## 1.8.0 - 2026-09-06

**Highlights:** A new protected organization-ruleset workflow independently checks Crabbox releases. Swift release repairs restore reliable container execution, signing-key import, draft creation, and keychain cleanup.

- Add a protected organization-ruleset workflow that independently runs the Crabbox macOS release snapshot gate outside the target repository; thanks @vincentkoc.
- Repair Swift release container execution, signing-key import, and draft lookup; isolate draft uploads from caller source and restore signing-keychain state even when setup fails; thanks @steipete.
- Clear Actions credential variables before Swift independent verification executes the unpacked CLI; thanks @SebTardif.
- Preserve bounded, sanitized GitHub error details when Homebrew tap repository or workflow preflight fails, with authenticated live failure coverage; thanks @steipete.
- Refresh pinned release actions to checkout v7, setup-go v7, github-script v9, and upload-artifact v7, and update Electron build defaults to pnpm 11.25.0 and GoReleaser 2.18.0; thanks @steipete.
- Add the repository owner as a co-owner and use valid CODEOWNERS entries for release-workflow trust anchors; thanks @vincentkoc.
- Add an MIT license; thanks @vincentkoc.

## v1.7.5 - 2026-08-03

- Retry transient GitHub 5xx responses while downloading verified release assets before publication across the Go, Swift, and Electron workflows.

## v1.7.4 - 2026-08-03

- Upgrade artifact downloads to `actions/download-artifact` v8.0.1 for the Node 24 runtime and fail-closed digest verification.

## v1.7.3 - 2026-08-03

- Wait for pending or not-yet-created CI checks on the exact frozen release commit while preserving immediate failure for terminal non-green results.

## v1.7.2 - 2026-08-02

- Make post-publication retries verify and reuse an identical public release, delete the redundant retry draft, and continue downstream handoff and closeout.

## v1.7.1 - 2026-08-02

- Accept literal Homebrew `version_scheme` metadata and adjacent complementary CPU branches while retaining fail-closed formula verification.

## v1.7.0 - 2026-08-02

- Add a reusable Electron desktop release pipeline for Go server assets plus signed, notarized, and stapled macOS DMG/ZIP apps, Windows NSIS/ZIP, Linux AppImage/DEB, exact checksum inventory, dual native verification, bound publication, and closeout.

## v1.6.1 - 2026-08-02

- Validate Swift CLI signing and notarization secrets before creating a consumer tag, and bind tag freezing to the exact annotated object observed during source validation.

## v1.6.0 - 2026-08-02

- Add a reusable SwiftPM CLI release pipeline with frozen-source tags, universal Darwin CLI and arm64e/arm64/x86_64 helper packaging, resource bundles, Developer ID signing and notarization, Linux archives, dual native verification, exact draft binding, Homebrew handoff, and closeout.

## v1.5.3 - 2026-08-02

- Fail before tag creation when required macOS signing or notarization credentials are unavailable, and reject tag refs that appear, disappear, or change after release-target validation.

## v1.5.2 - 2026-08-02

- Authenticate the post-publication GitHub API verification so anonymous rate limits cannot turn a successfully published release into a failed run before Homebrew handoff and closeout.

## v1.5.1 - 2026-08-02

- Keep signing, verification, publication, Homebrew handoff, and release
  closeout running when the optional split-host build is intentionally skipped,
  while still requiring every direct dependency to succeed.

## v1.5.0 - 2026-08-02

- Add optional split-host CGO builds that merge a macOS GoReleaser matrix with fixed-toolchain Linux/Windows outputs, route reproducible non-Darwin rebuilds through the split config, and allow versionless root `package.json` build manifests.

## v1.4.1 - 2026-07-27

- Bound primary and independent GoReleaser builds to two concurrent targets so memory-heavy callers can complete reliably with identical build scheduling.

## v1.4.0 - 2026-07-27

- Add an opt-in, fail-closed reproducible rebuild gate that independently rebuilds staged Linux and Windows binaries, requires byte identity, and records both digests in the verifier-bound asset inventory.

## v1.3.1 - 2026-07-27

- Let callers opt into event-scoped CI evidence so unrelated scheduled workflows on the same commit cannot permanently block release validation.

## v1.3.0 - 2026-07-27

- Preserve established checksum asset names and opt-in archive documentation files while keeping existing callers' release bytes unchanged by default.

## v1.2.0 - 2026-07-27

- Preserve GoReleaser's allowlisted per-target archive formats, add optional stable-identifier and SSH-signed-tag policies, and make the universal Darwin artifact configurable without weakening signing, notarization, inventory, or provenance verification.

## v1.1.1 - 2026-07-18

- Accept the live taps' closed, static `Hardware::CPU.arm?`/`intel?` platform branches, including the 64-bit qualifier, while continuing to reject dynamic Ruby evaluation.

## v1.1.0 - 2026-07-18

- Add auto-detected, overrideable nFPM `.deb`/`.rpm` assets with verifier-bound package metadata and checksums, plus an opt-in `macos-15` GoReleaser build host for native Darwin/CGO projects.

## v1.0.0-alpha.13 - 2026-07-18

- Bind Homebrew handoff to GoReleaser target metadata in the independently verified asset inventory, dispatch exact per-platform filenames and SHA-256 values, require tap-side download re-hashing, and update artifact actions to Node 24 releases.

## v1.0.0-alpha.12 - 2026-07-18

- Decouple Homebrew tap selection from signing identity, use the live three-field dispatcher contract, wait for its newly observed run, and require parser-validated formula release-asset hashes to match both verifier attestations.

## v1.0.0-alpha.11 - 2026-07-18

- Publish the exact dated changelog section as a verifier-attested, checksum-bound release body, and diagnose closeout PR failures with the required repository Actions workflow-permission settings.

## v1.0.0-alpha.10 - 2026-07-18

- Stop applying app-bundle `spctl --type execute` policy to bare Mach-O CLIs; retain strict signature, designated-requirement, hardened-runtime, and online notarization checks, with `spctl` guarded for future `.app` artifacts.

## v1.0.0-alpha.9 - 2026-07-18

- Move independent verification to the run's immutable Actions artifact with `actions: read` only, then bind every unpublished draft asset name and digest to both architecture attestations immediately before publication.

## v1.0.0-alpha.8
- Drop `target_commitish` from draft creation (Actions token rejects raw SHAs with 403); assert the frozen tag's peeled commit instead — same trust property, working API call.

## v1.0.0-alpha.7
- Extend notarization-ticket propagation wait to 15 minutes with exponential backoff (Apple CDN propagation regularly exceeds the previous 60s window).

## v1.0.0-alpha.6
- Normalize codesign's `/* exists */` display annotation in designated-requirement comparisons (both sign and verify normalizers).

## 1.0.0-alpha.5 - 2026-07-17

- Add labeled sanitized macOS signature diagnostics and normalize codesign's designated-requirement quote and `Executable=` display differences in both signing and independent verification.

## 1.0.0-alpha.4 - 2026-07-17

- Make retries reuse the existing annotated version tag's reachable peeled commit as the immutable validation and release target instead of trying to retarget it to a newer default-branch head.

## 1.0.0-alpha.3 - 2026-07-17

- Make macOS signing resolve the validated certificate by SHA-1 hash while temporarily scoping the ephemeral keychain into the user search list and restoring the original list on every exit path.

## 1.0.0-alpha.2 - 2026-07-17

- Gate releases on branch-required status contexts by default, with optional strict all-check enforcement and a conservative fallback for repositories without required checks.

## 1.0.0-alpha.1 - 2026-07-17

- Add the fleet-standard reusable Go CLI release workflow, independent macOS verification, Homebrew handoff, closeout PR, documentation, example caller, and validation.
