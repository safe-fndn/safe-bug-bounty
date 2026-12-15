# Safe Bug Bounty

The permissionless on-chain submission bond for the Safe bug bounty. To submit a report, you lock a fixed amount of SAFE in the `BountyBond` contract, and the bond is automatically tied to your submission. Once the lockup period ends, you can always claim the full bond back. The bond is intended to not cost honest researchers anything, as the bond is paid back in full; but increasing the barrier to entry for low-effort, LLM-generated reports.

## Deployment

`BountyBond` is deployed on Ethereum mainnet at [`0x24cd2c2B99E4028C1b983934c943112B3cd3cBb6`](https://etherscan.io/address/0x24cd2c2B99E4028C1b983934c943112B3cd3cBb6#code), from commit `0221a23`, with:

| Parameter    | Value                                                                |             |
| ------------ | -------------------------------------------------------------------- | ----------- |
| Token        | `0x5aFE3855358E112B5647B952709E6165e1c1eEEe`                         | SAFE        |
| Amount       | `1337000000000000000000`                                             | 1337.0 SAFE |
| Lockup       | `2592000`                                                            | 30 days     |
| CREATE2 salt | `0x0000000000000000000000000000000000000000000000000000000000000000` |             |

This deployment was made through the [Safe singleton factory](https://github.com/safe-fndn/safe-singleton-factory). The scripts now deploy through the [EIP-7997](https://eips.ethereum.org/EIPS/eip-7997) deterministic deployment factory instead (see [Tools](#tools)), so with the same defaults `just deploy` writes a bundle for a new address, `0xAA48c83BeF1D8BD9EDd84BE2CF2B0786E5680116`. Bundles written by `just bond` and `just claim` target that new address too, so do not use them on mainnet until `BountyBond` is deployed there.

## Setup

Requires Python 3.13 and [`just`](https://github.com/casey/just).

```sh
just setup
```

This creates a `.venv` virtual environment and installs the pinned dependencies from `requirements.txt`. The `just` recipes use `.venv` directly, so it does not need to be activated. Run `just` to list all recipes.

## Submitting a report

Please carefully read the [bug bounty rules](https://docs.safefoundation.org/security/bug-bounty) before submitting a report. Reports are sent by email, and a bot passes a report on to the triagers only if it follows the submission rules and was bonded before it arrived. To bond and send a report:

1. Set up the scripts with `just setup`.
1. Write the bond bundle with `just bond --owner <address> --email <the From address> --subject <subject>`. Keep the printed subject, which ends in a random salt, and the bond ID.
1. Execute the bundle, in the Safe Transaction Builder or by sending its two transactions from an EOA in order, and wait until the bond transaction is in a block. Waiting for finality (about 15 minutes on mainnet) removes the risk of a reorg. The bond's block timestamp must be at or before the time the email arrives.
1. Optionally, send the email to yourself first, download it as an `.eml` file and run `just submission FILE.eml --owner <address>`. The printed bond ID must match.
1. Send the report to the bug bounty address as a **new** email (not a reply), from exactly the bonded address, with exactly the printed subject, and with text or HTML parts only: no attachments or inline images.
1. An email that arrives before its bond is never checked again: send it again as a new email. Another email with the same address and subject is flagged to the triagers as a re-used submission.
1. After the 30-day lockup, claim the bond back with `just claim --owner <address> --bond-id <ID>`. Claiming it before the email arrives leaves the email unbonded.

## Tools

The scripts in `scripts/` are utilities for bonding bug bounty submissions. Bonds are posted and claimed on-chain, but the scripts never use private keys or connect to a node. Scripts that assist with on-chain interactions write a Safe Transaction Builder bundle (a JSON file in `bundles/`) that the owners of a Safe import into the Transaction Builder in the Safe UI, where it is simulated before being signed and executed.

Transactions are only written as Safe Transaction Builder bundles. To use an EOA instead, send the transactions in the bundle yourself: each one has a target (`to`), a value and either raw call data or a contract method with its arguments, in order.

`BountyBond` is deployed with `CREATE2` through the [EIP-7997](https://eips.ethereum.org/EIPS/eip-7997) deterministic deployment factory at `0x4e59b44847b379578588920cA78FbF26c0B4956C`, so its address depends only on its deployment parameters. The scripts cannot check the chain, so before executing a deployment bundle, check that the code at the factory address has keccak256 `0x2fa86add0aed31f33a762c9d88e807c475bd51d0f52bd0955754b2608f7e4989`, the runtime code required by EIP-7997. The factory's keyless deployment transaction is signed with secp256k1, so only deploy to chains where the factory is a predeploy or is already deployed, and never deploy the factory yourself. Earlier versions of the scripts deployed through the [Safe singleton factory](https://github.com/safe-fndn/safe-singleton-factory), which is deployed to each new chain with a transaction signed by a secp256k1 key, so the addresses differ. All scripts accept the same options, which default to the production values:

| Option           | Default                                                              |                             |
| ---------------- | -------------------------------------------------------------------- | --------------------------- |
| `--chain-id`     | `1`                                                                  | Chain of the bundle         |
| `--token`        | `0x5aFE3855358E112B5647B952709E6165e1c1eEEe`                         | Bond token (SAFE)           |
| `--amount`       | `1337000000000000000000`                                             | Bond amount (1337.0)        |
| `--lockup`       | `2592000`                                                            | Lockup in seconds (30 days) |
| `--create2-salt` | `0x0000000000000000000000000000000000000000000000000000000000000000` | `CREATE2` salt              |

### Deploy

```sh
just deploy [options]
```

Writes a bundle that deploys `BountyBond` and prints the address it will have.

### Post a bond

```sh
just bond --owner SAFE --email EMAIL --subject SUBJECT [options]
```

Writes a bundle that approves the bond amount and bonds the submission, with the Safe `--owner` as the bond owner. It prints the bond ID, which you need to claim the bond back.

The email must be the plain address (`local@domain`, without a display name) that the report is sent from. It is trimmed and lowercased. Non-ASCII addresses are accepted, but lowercasing depends on the Unicode version, so for rare characters (newly encoded ones, and less common Latin, Cyrillic and other cased scripts) the script warns that the bounty bot may lowercase them differently, and the bond may then not match the submission. The subject is trimmed and must be printable ASCII, without `=?` (which the bounty bot reads as the start of an encoded word). A random salt ` (0x<32 hex digits>)` (128 bits of entropy) is appended to the subject. Emails and subjects are often guessable, and the salt is required so that the bond cannot be linked to a guessed email and subject. **Submit with the subject exactly as printed**, since the salt cannot be recovered. Use `--no-salt` only if the subject already ends in at least 128 bits of random text that you added yourself.

### Claim a bond

```sh
just claim --owner SAFE --bond-id ID [options]
```

Writes a bundle that claims the bond back to the Safe that posted it. The claim only succeeds once the lockup has passed; otherwise the Safe UI simulation shows why it reverts.

### Check a submission

```sh
just submission FILE.eml [--owner SAFE] [options]
```

Reads a submission email, such as one downloaded from Gmail with "Download message", and prints its sender, subject and submission hash. With `--owner`, it also prints the bond ID for that Safe, which can be compared with the bonds posted on-chain. The email must have a single sender, `local@domain` or `Name <local@domain>` as the bounty bot reads it (no comments, groups, quoted local parts or domain literals, and with the same warning for non-ASCII addresses as `just bond`), and a single subject; the subject must follow the same rules as in `just bond` (an encoded subject is only decoded in the narrow form that the bounty bot accepts: RFC 2047 encoded words in `us-ascii`, `utf-8` or `iso-8859-1`, separated from other text by spaces); and the email must not have attachments (or file names) or any parts other than `text/plain`, `text/html`, `multipart/alternative` and `multipart/mixed`.

The email must also be a new email, not a reply (with an `In-Reply-To` header) or automated (with an `Auto-Submitted` header other than `no`), which the bounty bot ignores, and have one valid `Message-ID`. A draft without a `Message-ID` is accepted with a note, since the mail client adds one when sending.

For emails received through the bug bounty mailing list, whose sender is rewritten to the list's address, use `--original-sender` to take the sender from the `X-Original-Sender` header instead.

## Development

### Repository layout

- `contracts/BountyBond.vy`: the bond contract (Vyper).
- `scripts/`: utilities for bonding bug bounty submissions.
- `tests/`: contract and script tests (pytest and titanoboa).
- `certora/`: formal verification specs (Certora Prover).
- `docs/`: audit reports.

### Tests

The tests use [pytest](https://docs.pytest.org) and [titanoboa](https://github.com/vyperlang/titanoboa), which runs the contracts in a local Python EVM. Contract tests are in `tests/contracts/` and script tests in `tests/scripts/`.

```sh
just test
```

### Linting

The Python, Markdown and `Justfile` are formatted, and the Python is linted.

```sh
just lint
just fix
```

### Formal verification

The [Certora Prover](https://docs.certora.com) proves three properties of `BountyBond`, each with a spec in `certora/specs/` and a config in `certora/conf/`:

- `ClaimAfterLockup`: a bond can always be claimed by its owner after its lockup.
- `NoOverClaim`: nobody can claim more tokens than they bonded.
- `BondLiveness`: nobody can prevent a new submission from being bonded.

Running the prover requires Java 19 or later (21 recommended) and a Certora key in `CERTORAKEY`:

```sh
just certora ClaimAfterLockup
```

## Audits

- [By ack3](docs/audit.md)
