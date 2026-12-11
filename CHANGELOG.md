# Changelog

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
