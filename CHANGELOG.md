# Changelog

## 2.7.2 (unreleased)

- **Autonomy lab follows one product from pilot to fleet.** Six short programs in place of the generic
  planning demos: `pilot.rav` (one joint, wrong units and unsafe commands refused, emergency stop),
  `safety.rav` (the release gate, with a planted bug the prover finds), `mission.rav` (a robot picks and
  packs a kit in the parts store), `fleet.rav` (SephOS robots on Tulpa Link), `records.rav` (new: signed,
  tamper-evident fleet records on your own network) and `rover_sim.rav` (a field fault reproduced, ending
  in the issue record a LoQi support engagement needs). `tests/lab_test.rav` runs them all.

- **LoQi from the Help menu.** **Help ▸ LoQi Workspace & Plans…** explains what LoQi adds (cloud
  Tulpa and SephOS sandboxes, encrypted team spaces, Dev Hub bounties) with its plans (Community
  free, Pro $15/mo, Team $24/member/mo) and HermiTech support (Priority $149/mo,
  extra hours $95), and opens LoQi's plan page or the support page. **Help ▸ Get HermiTech
  Support…** goes straight to support. The LoQi address can be overridden with the `loqi/url`
  setting.
- **Paid packages and bundles in the Packages view.** Prices show in search results, on package
  pages and in the publish preview. Paid package pages have **Buy** (HermiTech checkout in the
  browser) and **I've paid**, which collects the purchase for your publisher key and unlocks
  **Install**. The Publish page has a **Sell packages** section: seller status with HermiTech's
  current fee (15%, 10% or 5% by your last 90 days of sales), **Set up selling…** (plan check and
  Stripe payouts), **Restore purchases**, and bundle publishing (up to $10). Packages sell for up to
  $3.00. This needs a Tulpa toolchain with `tulpa pkg buy`, `entitlements`, `seller` and `bundle`;
  older toolchains keep browsing and installing free packages. See docs/packages.md.

- **No crash when two copies start together.** On first run an installed IDE copies its sample
  workspace and models to the user's folder. Two copies started at once (a second click while a
  slow machine is still opening the first) both found that folder missing and both copied into
  it; the slower one's copy failed on the folder the faster one had just made, and the IDE
  aborted before its window opened (seen on the SephOS desktop image as a SIGABRT). The copy now
  goes to a temporary name and is renamed into place; losing the race, or any copy error, is
  logged and the IDE starts with what is there.

## 2.7.1 (2026-12-11)

- **Fits the screen on launch.** On a screen smaller than 1440×860 (a laptop, a VM window) the IDE
  opens maximised to the screen's work area instead of a fixed size; on larger screens it opens
  centred at 84 % as before. The columns are proportioned to the window so the editor stays the main
  area: the simulator column opens on its own only when the window is at least 1560 px wide
  (otherwise it is one click away on the activity bar), and the side bar and Tulpa AI take narrower
  columns on smaller screens. Reset Layout applies the same rules.
- Smaller minimum widths (Tulpa AI 260 px, 3-D view 280×200, run-target box 190 px): the window's
  minimum width drops from 1202 px to 603 px (901 px with the simulator open), so it never opens wider than a 1024×768 screen. The side bar sizes to the page on show, and the shove controls sit in a 2×2 pad.

## 2.7.0 (2026-12-11)

- **Packages view** (activity bar, `Ctrl+Shift+X`): browse and search the Tulpa package registry
  with sorting and an `@author` filter; package pages with the rendered README, versions,
  changelog, dependencies, API, license, downloads and platforms; author pages; install,
  update, pin, unpin and remove through `tulpa pkg`; installed packages with available updates
  and dependency conflicts; a publish flow that validates, runs the package's tests, previews
  the listing and always asks before uploading; offline use from the toolchain's cache.
  See [docs/packages.md](docs/packages.md). Needs Tulpa 3.7 (`tulpa pkg outdated/author/pin/resolve`), which the installer bundles.
- **Settings ▸ Package Registry…** chooses the registry for browsing and publishing.
- Docs: repository links point at `dotRAV_IDE`; Tulpa is public, so CI needs no token.

## 2.6.0

- VS Code-style activity bar and side bar (Explorer with Outline, Search in files, Run &
  configurations), with simulator, Tulpa AI and panel toggles.
- Tulpa AI chat column (collapsible, `Ctrl+Alt+B`), with the API key in the OS credential store.
- Third-party license notices and a license guard for bundled components.
