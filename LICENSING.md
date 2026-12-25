# Licensing

.RAV IDE (formerly HermiSim) 2.3.0 and later are licensed under the [Business Source License 1.1](LICENSE)
(SPDX: `BUSL-1.1`). The licensor is HermiTech Holdings LLC.

| You want to | Allowed? |
|---|---|
| Read, build, modify and redistribute the source | Yes |
| Evaluate, develop, test and simulate (any non-production use), including inside a company | Yes |
| Use it in production for personal projects, education or academic research | Yes (Additional Use Grant) |
| Use it in production commercially | With a commercial license from HermiTech Holdings LLC |

**Change Date.** Four years after a version is published, that version becomes available
under the Apache License 2.0. Each version has its own date.

**Earlier versions.** HermiSim 2.2.0 and earlier were released under the BSD 3-Clause license
and stay under it; the new license applies from 2.3.0.

**Plans and commercial licenses.** .RAV IDE uses the same plans as Tulpa (USD):

| Plan | Price | Commercial production use | Sell paid Tulpa packages and bundles |
|---|---|---|---|
| Community (BSL 1.1) | Free | No (personal, education and research only) | No (free packages only) |
| Developer Pro | $19/month or $190/year | No | Yes |
| AI Suite | $29/month or $290/year | No | Yes |
| Startup license | $1,200/year | Under $2M revenue or funding, up to 1,000 deployed devices | Yes |
| Commercial license | $6,000/year | Up to 10,000 deployed devices, 10 engineering-support hours a year | Yes |
| OEM / Embedded | $0.75 to $2 per unit, $15,000 annual minimum | Redistribution in shipped products, white-label rights | Yes |
| Enterprise | Custom | Unlimited devices, indemnity and source escrow | Yes |

Paid packages sell for up to $3.00 each and library bundles for up to $10.00, through the
Packages view. HermiTech's fee is 15% of a seller's last 90 days of sales under $1,000, 10% from
$1,000 to $10,000 and 5% above. Card processing (2.9% + 30¢ by default) is passed through to the seller. Selling packages doesn't by itself license shipping Tulpa or
.RAV IDE inside your own product; that needs a commercial license.

**Getting a license.** Request a quote at https://hermi-tech-web.vercel.app/pages/marketplace/#licensing
or contact HermiTech Holdings LLC through https://github.com/LoQiseaking69/dotRAV_IDE.

**Third-party components.** .RAV IDE's interface is built on Qt for Python (**PySide6**) under the
GNU LGPL v3, which permits commercial, closed-source distribution. It does not use PyQt. The
installer ships Qt as unmodified, replaceable shared libraries, includes the license texts, and
excludes the Qt modules that are available only under the GPL. `tools/license_guard.py` enforces
this in tests and in the installer build. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

This page is a summary. The [LICENSE](LICENSE) file is the license.
