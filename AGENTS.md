# AGENTS.md

Native SwiftUI app for iOS 17 or newer, intended for direct installation on an
enrolled device. Use `cf-site` when a website is sufficient, `macos-app` for a
macOS app, and `appstore-app` for TestFlight or App Store distribution.

## Generated project

`project.yml` is the source of truth. The generated `.xcodeproj` and
`App/Info.plist` are ignored. Edit `project.yml`, then run `just gen`. Source
files below `App/` and `Tests/` are discovered by XcodeGen.

XcodeGen belongs in the declared developer environment. `just gen` resolves the
real executable behind `command -v xcodegen`; keep this because Nix and other
package managers may expose it through a symlink, and XcodeGen locates its
settings presets relative to the real binary.

All Xcode commands quote project and build paths. Derived data defaults to
`$HOME/Library/Developer/Xcode/DerivedData/CHANGEME`, outside the synced source
tree, and can be overridden with `IOS_DERIVED_DATA`.

## Signing and installation

- `just test` runs on `IOS_TEST_DESTINATION`, or the documented default, with
  local ad hoc signing: `CODE_SIGN_IDENTITY=-`, `CODE_SIGNING_ALLOWED=YES`, and
  `CODE_SIGNING_REQUIRED=YES`. This needs no developer account and permits real
  simulator Keychain access.
- `just check` performs an unsigned generic simulator build and needs no Apple
  account.
- `just build` requires `IOS_DEVELOPMENT_TEAM` and `IOS_DEVICE_ID`. It uses
  Xcode-managed Apple Development signing, builds Debug, and installs with
  `devicectl`.
- `just deploy` additionally requires `IOS_PROFILE`. It archives Release with
  an installed Apple Distribution identity and Ad Hoc profile, exports
  `build/<App>.ipa`, publishes it to the shared install page, then installs
  it with `devicectl`.
- Every new installable build must replace the app's entry on the shared
  install page, including builds also installed over Wi-Fi or cable. Verify
  the served manifest and IPA version/build before reporting delivery complete.
  A delivered Debug `.app` also needs a verified Ad Hoc `.ipa` for the page.
  `_install` publishes `.ipa` artifacts before attempting device installation;
  publish downloaded CI artifacts with `just ota` before other install paths.
- `IOS_INSTALL_HOST` (optional, `build` and `deploy`) is the ssh host of the
  Mac the phone is paired to. When set, the artifact is copied there and
  `devicectl` runs there, so a build host without the phone can still
  install. Unreachable host: the recipe prints the artifact path and the
  install command and exits non-zero; it never retries.
- Install order: local network first (`devicectl`, direct or through
  `IOS_INSTALL_HOST`). When that fails because the phone is unreachable, do
  not pick a fallback yourself: ask the owner whether they prefer the
  **tailnet install link** (`just ota`, one tap on the phone, any network,
  needs the `.ipa` from `just deploy`) or the **cable** (they plug the phone
  into the paired Mac, then the printed install command runs). `just ota`
  adds the app to the machine's one shared install page
  (`https://<tailnet name>/install/`) and returns; give the owner the URL it
  prints. Every agent's apps share that page: a new app is appended, a newer
  build replaces its entry, entries expire after 48 h, and the page server
  removes itself once the list is empty.

For an explicitly approved retained build, verify the IPA and its embedded
targets first. Pass the earliest signing certificate or provisioning profile
expiry to `scripts/ota-install.py --retain-until <ISO-8601-with-timezone> <IPA>`.
The existing publisher invocation keeps the temporary 48-hour window.
`scripts/ota-install.py --withdraw <bundle-id>` removes that bundle's listing
and downloadable files.

The flake exports the `ota-install` package and the optional Home Manager
service. Start it with `services.ota-install.enable = true` to verify the
loopback listener before enabling `publishRoute`. The managed service
continues serving the same shelf and expires entries even when it is empty.
For rollback, switch to the staged configuration first, then run
`ota-install restore-legacy` to restore the saved server and private route.
- `just run` builds Debug for `IOS_TEST_DESTINATION`, boots that simulator if
  needed, installs and launches the app, and prints `bundle=<id>
  simulator=<udid>` for simulator tooling.
- `just logs` requires `IOS_DEVICE_ID`. Device logs are readable only when the
  installed build and profile permit them.

The shared install page ships its own phone-and-download favicon and opaque
home-screen icons. The SVG master and its rendered PNG sizes are embedded in
`scripts/ota-install.py`, so the installed publisher remains self-contained.
Keep icon links under the supplied base URL, including the `/install` prefix,
and verify them with `python3 -B scripts/ota_install_test.py`.

## Iterate locally, CI after the owner confirms

- While iterating, build, sign and install from the build host: `just build`
  (Debug), or a local Ad Hoc `.ipa` from the same helper CI uses
  (`python3 scripts/sign-ios.py --project CHANGEME.xcodeproj --scheme CHANGEME
  --output build/adhoc` with the `.env.tpl` signing material in the
  environment), then `just ota` and the device install. Never push, tag or dispatch
  CI only to get an installable build.
- Ask the owner whether iteration is done before dispatching `build-ios.yml`;
  after they confirm, install from the verified CI artifact.
- **CI hygiene.** Checks run on pushes to `main` and on pull requests and
  cancel superseded runs (`concurrency`, `cancel-in-progress`); cancelled
  runs send no failure mail. Slow UI or accessibility suites run on demand
  (`workflow_dispatch`) or before a release, never on every push, branch or
  tag. A workflow that needs secrets skips in the template repo itself.

## Verify

1. Logic: `just test` (write the test first).
2. The running app: `just run`, then drive the simulator - taps, text,
   screenshots with the accessibility tree - and read its console.
3. Hardware-only behavior (camera, microphone, push): `just build` on the
   phone, then the one check only a human can do.

Procedure, simulator tooling and gotchas: the `apple-dev` skill.

Do not add team IDs, device IDs, profile names, certificate locations, personal
bundle prefixes, or credential-provider commands to app/runtime code. Signing and
device enrollment use Xcode, Keychain Access, the Apple Developer portal, and
the environment-variable interface documented in README.md. Development
profile validity comes from the enrolled account and generated profile; do not
describe all development installs as lasting seven days.

## Conventions

- Analytics is opt-in for each scaffolded project. Ask the project owner before
  keeping it. Personal and internal apps default to no analytics. When declined,
  remove the PostHog package and both target dependencies from `project.yml`,
  then remove the PostHog import, key, and initializer from `App/App.swift`.
  When adopted, provision a dedicated PostHog project, fill its publishable key,
  keep autocapture disabled, and record only explicit named events.
- Keep source files flat under `App/` until their count justifies `Views/`,
  `Models/`, or `Services/`.
- Store no secrets in the app bundle. User-entered credentials belong in
  Keychain. Shared nonsecret preferences may use App Group defaults when the app
  has that entitlement.
- Use `App/Assets.xcassets`; supply one 1024 by 1024 AppIcon and let iOS produce
  other sizes. The icon is required (the `icons` skill; `just check` gates it).
- Version label: the settings screen, or the main view's footer until there
  is one, shows `VersionLabel()` ("Version <short> (<build>)", small secondary
  text) from `App/VersionLabel.swift`. It reads `Bundle.main` at run time, so
  `MARKETING_VERSION` / `CURRENT_PROJECT_VERSION` in `project.yml` stay the
  single version source: no hardcoded copy, nothing beyond the public version.
  CI archives override the build number with the run number (`BUILD_NUMBER`,
  passed by `sign-ios.py` as `CURRENT_PROJECT_VERSION`), so every Ad Hoc build
  is distinguishable on the phone and the install page; local builds keep 1.
  Keep it when restyling.

## New-project checklist

Delete this section after scaffolding.

0. **App icon, non-negotiable.** Add a real 1024x1024 PNG to
   `App/Assets.xcassets/AppIcon.appiconset` and name it in `Contents.json`,
   designed per the `icons` skill ("A project's own icon": subject +
   function, opaque full-bleed square). Once the app is named, `just check`
   fails while it is missing or not 1024x1024.
1. Replace `com.example.CHANGEME` in `project.yml` with the chosen reverse-DNS
   bundle ID. Replace remaining `CHANGEME` with the app's PascalCase name.
   Replace `PROJECT_TITLE` in `.env.tpl` and workflow vault/item references with
   its Title, preserving spaces.
2. Ask whether the app gets analytics. Personal and internal apps default to no;
   remove or configure the existing PostHog wiring as described above.
3. Run `just gen`, `just check`, and `just test`. Override
   `IOS_TEST_DESTINATION` when the default simulator is unavailable or in use.
4. Complete the README enrollment steps, then set `IOS_DEVELOPMENT_TEAM` and
   `IOS_DEVICE_ID` for `just build`.
5. For an Ad Hoc release, bootstrap CI as documented in README.md and dispatch
   the encrypted signing workflow. Local fallback: install the distribution
   certificate/profile, then set `IOS_PROFILE` for `just deploy`.

## CI Ad Hoc signing

`.github/workflows/build-ios.yml` is manual dispatch only. It uses the project's
single `OP_SERVICE_ACCOUNT_TOKEN` GitHub secret and the approved shared Apple
Signing vault exception. `.env.tpl` and workflow refs are bootstrap manifests;
provider access stays there, outside the generic signer and app. Device selection
is the project's ENV `IOS_DEVICE_ID`, required by CI and checked against both
source and exported profiles. Never print signing values or device identifiers.

`scripts/sign-ios.py` exports exactly `App.ipa`, with temporary keychain/profile
cleanup and app-target-only `IOS_PROFILE`. Keep helper regression tests passing,
including the actual macOS certificate extraction test. Unsupported entitlement
shapes fail closed. No global provisioning profile build setting.

Every dispatch accepts a public `artifact_recipient` age key whose private
identity stays temporarily with the operator. Upload only encrypted `App.ipa.age`
with one-day retention. Public-repo artifact login is not confidentiality; the
embedded profile necessarily includes registered devices. Never upload separate
profiles, P12s, keychains or raw signing logs. Installation is a separate owner
choice; a successful workflow is not a successful phone installation.
