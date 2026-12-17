# Packages view

The **Packages** view (activity bar ▸ box icon, or **View ▸ Packages**, `Ctrl+Shift+X`) is .RAV
IDE's front end to the Tulpa package registry. It never edits `tulpa.json` or `tulpa.lock`
itself and never talks to the registry on its own: every action runs the matching `tulpa pkg`
command from the toolchain, so the IDE and the CLI always agree.

It needs a Tulpa toolchain with `tulpa pkg outdated`, `author`, `pin` and `resolve` (Tulpa 3.7
or a build from main). With an older toolchain the view says so instead of showing a broken list.

## Browse

- Type to search names, descriptions and keywords. `@handle` in the search box filters by
  author, for example `@LoQiseaking69 ui`.
- Sort by **Most downloaded**, **Recently updated**, **Newest**, **Name** or **Top rated**, and
  filter by kind.
- Click a package to open its page; right-click for **Add to project** and **Author page**.

## Package pages

A package opens as a tab next to your files:

| | |
|---|---|
| Header | Description, author (links to the author page, ✓ if the registry verified them), latest version, license, kind, downloads, rating, supported platforms, capabilities, repository, and any security advisories |
| **Readme** | The package's README.md, rendered |
| **Versions** | Every version with channel, publish date, required Tulpa, platforms and capabilities (yanked versions are marked) |
| **Changelog** | CHANGELOG.md of the latest version |
| **Dependencies** | What the latest version depends on; double-click to open one |
| **API** | Documented top-level functions, structs and constants, plus the package's examples |
| **License** | The package's LICENSE file |

**Install** adds the package to the open project (`tulpa pkg add`), at the version picked in the
version list or the newest compatible one. On a package the project already uses, the same
button reads **Update**, and **Pin** / **Unpin** and **Remove** appear.

## Installed

The open project's packages (from `tulpa pkg outdated`):

- **Installed** and **Latest** columns. `↑ 1.2.0` means an update your requirement allows;
  `(latest 2.0.0)` or `(outside your range)` means a newer major version you'd have to opt into.
- 📌 marks a pinned package (`=1.0.0` in `tulpa.json`); **Update all** leaves pins alone.
- Packages pulled in by other packages are marked *(dependency)*.
- A red **Dependency conflict** box shows `tulpa pkg resolve`'s explanation when the
  requirements can't all be met, with every requirement involved.
- Right-click a package for **Update**, **Pin** / **Unpin** and **Remove**.
- A folder without `tulpa.json` offers **Create tulpa.json** (`tulpa pkg init`).

Dependencies install into `tulpa_modules/`; after any change the view refreshes the project tree
and restarts the language server so new imports resolve.

## Publish

Your identity is the Ed25519 **publisher key** on this computer (`tulpa pkg key`); there are no
accounts or passwords, and every upload is signed with that key. Back the key file up: losing
it means losing the ability to publish new versions of your packages.

1. In **Publish**, set your **handle** (unique on the registry; it's how people find you), name
   and URL, and click **Save profile**.
2. Pick the package folder (the open project by default) and click **Check & preview…**.
3. The dialog validates the manifest, README, license and description, runs the package's tests
   (`tests/*.rav`, `*_test.rav`) and the security scan, and shows:
   - a checklist: ✗ problems that block publishing, ! warnings worth fixing;
   - **Listing preview**: the README as the registry will show it;
   - **Details**: kind, license, platforms, capabilities, dependencies, files, SHA-256;
   - **Test output**.
4. **Publish…** is enabled only when there are no problems, and always asks for confirmation,
   naming the package, version, registry and your handle. Published versions are permanent:
   they can be yanked, never replaced.

The view uses exactly the flow any developer has on the command line:
`tulpa pkg publish --preview`, then `tulpa pkg publish --yes` after you confirm.

## Paid packages and bundles

Some packages cost money: up to **$3.00** for a package, or up to **$10.00** for a **library
bundle** of one developer's packages. Search results and package pages show the price.

**Buying.** On a paid package's page, **Buy $2.50** opens HermiTech checkout in your browser. After
paying, press **I've paid**: the IDE collects your *entitlement* (a HermiTech-signed receipt for
your publisher key) and **Install** appears. Purchases cover every version, and they belong to
your publisher key, so on another computer with the same key press **Restore purchases** on the
Publish page. In a terminal the same steps are `tulpa pkg buy <name> --wait` and
`tulpa pkg entitlements --restore`.

**Selling.** Selling needs a Developer Pro, AI Suite or Tulpa commercial license plan.

1. On the Publish page press **Set up selling…**. A HermiTech page opens: sign in, confirm your plan
   and set up payouts with Stripe.
2. Press **Seller status**. Once payouts are set up it shows your plan, your payout account and
   HermiTech's current fee, and it saves your *seller certificate*. Press it again to renew the
   certificate, which lasts 30 days.
3. Add `"price": "2.50"` to the package's `tulpa.json` (USD, $0.50 to $3.00) and publish as usual.
   The preview shows the price.
4. To sell a bundle, fill in **Bundle**, **Packages** (two or more of your own), **Price** (up to $10)
   and **Title**, then press **Publish bundle**.

HermiTech runs checkout and pays out through Stripe. Its fee is set by your sales over the last 90
days, and the rate is recalculated at every sale:

| Your sales over the last 90 days | HermiTech fee |
|---|---|
| Under $1,000 | 15% |
| $1,000 to $10,000 | 10% |
| Over $10,000 | 5% |

Card processing (2.9% + 30¢ by default) is passed through to the seller.

Paid code is released only to keys that bought it. For paid packages, the registry's API tab shows
the README and API reference but no examples. See the Tulpa
[packages guide](https://tulpa-website.vercel.app/docs/packages.html#paid-packages-and-library-bundles).

## Registry and offline use

- **Settings ▸ Package Registry…** sets the registry for browsing and publishing (`https://…`,
  `http://127.0.0.1:8470` for a local `tulpa registry serve`, or `file:///path`). Empty means the
  toolchain's default. A project's own `"registry"` in `tulpa.json` still decides where its
  dependencies come from.
- Everything the view has read is cached by the toolchain. When the registry can't be reached
  the view keeps working from that cache and shows an amber **Offline** banner with **Retry**;
  writes (install of something not cached, publish, profile) fail with a clear message.
