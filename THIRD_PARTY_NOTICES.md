# Third-party notices

This inventory documents third-party materials and distribution boundaries in the SimReplay v0.1
research preview. It is not legal advice and does not replace review of the authoritative license
terms.

Original SimReplay framework code and documentation are Apache-2.0 licensed. That project license
does not replace the terms governing the third-party materials below. Separately held sealed suites,
private attack reserves, hosted scoring, and commercial services are outside the public repository;
see `LICENSING.md`.

## Merck `simtrial`

SimReplay integrates `simtrial` 1.0.2 through an optional R subprocess/container adapter. The
Python wheel does not contain the `simtrial` package. The Dockerfile downloads its CRAN source
archive and verifies SHA-256:

```text
db3e3c5f582bbc019e4a8c02b40932547d4232de7ed8d3ca73c0b037b4c6b706
```

`simtrial` declares GPL-3.0 licensing:

- Project: https://github.com/Merck/simtrial
- CRAN source: https://cran.r-project.org/package=simtrial

Anyone distributing a built simulation image must create an SBOM and satisfy the license and source
obligations of `simtrial`, R, the base image, operating-system packages, and all transitive R
dependencies. SimReplay does not publish a prebuilt engine image in this research preview.

## ClinicalTrials.gov

The package contains a contact-free normalized catalog derived from 42 ClinicalTrials.gov API-v2
records captured on 2026-07-15. It records the source URL, retrieval timestamp, registry processing
date, byte count, SHA-256, and selected study-design facts for each original response. Raw responses,
professional contact details, and site-location lists are not distributed. SimReplay does not claim
ownership of the ClinicalTrials.gov database or endorsement by the U.S. Government.

- Source: https://clinicaltrials.gov/
- Terms: https://clinicaltrials.gov/about-site/terms-conditions
- API: https://clinicaltrials.gov/data-api/about-api

ClinicalTrials.gov data change daily, its guidance discourages stale static copies, and extracted
email addresses must not be used for marketing or promotion. The normalized catalog is an
intentional historical research commitment, not a source of current trial information; follow each
source URL for the current record. Any use or redistribution must preserve source attribution,
processing dates, and disclosure of SimReplay's selection and transformations. The project's
Apache-2.0 license does not assert proprietary rights over ClinicalTrials.gov data or override its
terms or third-party rights.

## UniProtKB

The repository and wheel include an unmodified UniProtKB `P0DTC2` FASTA used by the unscored
C-ImmSim interface. Credit: UniProt Consortium.

- Accession: `P0DTC2`
- Source: https://rest.uniprot.org/uniprotkb/P0DTC2.fasta
- Frozen on: 2026-07-13
- SHA-256: `399308ca13674141add24eb388b1b4fc3a84330350075c18be0b4261166f8086`
- License: CC BY 4.0
- UniProt license information: https://www.uniprot.org/help/license
- License text: https://creativecommons.org/licenses/by/4.0/

Copyrightable portions of UniProt databases are made available under CC BY 4.0. Use of this artifact
must preserve attribution to the UniProt Consortium and indicate if it is modified.

## C-ImmSim

The C-ImmSim executable, source code, genuine service output, and numerical trajectories are not
distributed by this repository. Included parser fixtures are hand-authored synthetic grammar tests
and explicitly state that they are not engine output.

SimReplay has no affiliation with or endorsement from the C-ImmSim authors or service operators.
No automated service access, captured-output redistribution, or commercial engine execution should
be claimed until written permission and acceptable licensing terms exist.

## Protocols and statistical-analysis plans

ModelBench documentation links to source trial records, protocols, and statistical-analysis plans.
Those documents are not copied into the Python package. Links and citations do not imply ownership,
affiliation, or endorsement.

## Python, R, container, and command-line dependencies

Pydantic is the only direct Python runtime dependency. Development, R, container, and operating
system dependencies retain their respective licenses. A released wheel or container should include
a generated dependency inventory and applicable notices.

Codex, Claude Code, and Cursor are external command-line tools and are not redistributed. Their
names identify interoperability targets and do not imply partnership or endorsement.
