"""
Computes the submission hash of a submission email (an `.eml` file, such as
Gmail's "Download message"), and its bond ID when given the bond's owner.
"""

import base64
import binascii
import re
import sys
from email import policy
from email.headerregistry import AddressHeader, HeaderRegistry
from email.parser import BytesParser
from pathlib import Path

from hexbytes import HexBytes

import common

# The bug bounty mailing list rewrites the `From` of messages it delivers to
# the list's address, and keeps the actual sender in `X-Original-Sender`.
ORIGINAL_SENDER = "X-Original-Sender"

# The default policy, with `X-Original-Sender` parsed as an address header like
# `From`. The registry is a copy, so that `policy.default` is not changed. The
# sender is read from the raw header (`read_sender`), but the bounty bot's
# test vector generator parses with this policy.
REGISTRY = HeaderRegistry()
REGISTRY.map_to_type(ORIGINAL_SENDER.lower(), AddressHeader)
POLICY = policy.default.clone(header_factory=REGISTRY)


def header_values(message, name):
    """
    The raw values of the headers of `message` named `name`, compared
    case-insensitively, each unfolded, as the bounty bot reads them.
    """
    return [
        unfold(value)
        for key, value in message.raw_items()
        if key.lower() == name.lower()
    ]


def unfold(value):
    """
    Unfolds a raw header value: removes each line break, CRLF or a bare LF,
    that is followed by a space or a tab, and nothing else.
    """
    return re.sub(r"\r?\n(?=[ \t])", "", value)


# The ASCII whitespace that the bounty bot trims (`trim_ascii` in Rust), which
# unlike `string.whitespace` does not include a vertical tab.
TRIM = " \t\r\n\f"


# The charsets of encoded words that are decoded. All three are ASCII-compatible,
# and decoded bytes are kept as they are.
CHARSETS = ("us-ascii", "utf-8", "iso-8859-1")


class EncodingError(Exception):
    """An encoded subject that is not of the narrow form that is decoded."""


def decode_subject(value):
    """
    Decodes the RFC 2047 encoded words in the (unfolded) subject `value`, as
    the bounty bot does. Every `=?` must start an encoded word of the form
    `=?charset?B?text?=` or `=?charset?Q?text?=` (see `decode_word`), that is
    the whole value or separated from its neighbours by spaces or tabs.
    Whitespace between two encoded words is dropped, and all other text is
    kept as it is. Decoded bytes are not converted from their charset, but kept
    one character per byte, so that only ASCII passes `normalize_subject`.
    Raises an `EncodingError` otherwise.
    """
    decoded, rest, after_word = [], value, False
    while (start := rest.find("=?")) != -1:
        text, rest = rest[:start], rest[start + 2 :]
        if text[-1:] not in ("", " ", "\t"):
            raise EncodingError("an encoded word must follow a space or tab")
        if not (after_word and not text.strip(" \t")):
            decoded.append(text)
        word, rest = decode_word(rest)
        if rest[:1] not in ("", " ", "\t"):
            raise EncodingError("an encoded word must be followed by a space or tab")
        decoded.append(word.decode("latin-1"))
        after_word = True
    decoded.append(rest)
    return "".join(decoded)


def decode_word(word):
    """
    Decodes the encoded word at the start of `word`, after its `=?`, and
    returns its bytes and what follows its `?=`. The charset is one of
    `CHARSETS`. The encoding is `B`, with canonical padded base64 text (zero
    padding bits), or `Q`, whose text is printable ASCII, with `_` for a space
    and `=XX` for a byte. The text is not empty. All but the text are
    case-insensitive.
    """
    parts = word.split("?", 3)
    if len(parts) != 4 or not parts[3].startswith("="):
        raise EncodingError("an encoded word must be =?charset?encoding?text?=")
    charset, encoding, text, rest = parts
    if charset.lower() not in CHARSETS:
        raise EncodingError(f"unsupported charset: {charset!r}")
    if not text:
        raise EncodingError("an encoded word must not be empty")
    if encoding in ("B", "b"):
        return decode_b(text), rest[1:]
    if encoding in ("Q", "q"):
        return decode_q(text), rest[1:]
    raise EncodingError(f"unsupported encoding: {encoding!r}")


def decode_b(text):
    """Decodes canonical padded base64 `text`, whose padding bits are zero."""
    try:
        decoded = base64.b64decode(text.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error):
        decoded = None
    # Re-encoding rejects non-zero padding bits, which `b64decode` ignores.
    if decoded is None or base64.b64encode(decoded).decode() != text:
        raise EncodingError("invalid base64")
    return decoded


def decode_q(text):
    """
    Decodes `Q` text: `_` is a space, `=XX` the byte with the hex digits `XX`
    (in either case), and every other printable ASCII character but `=` and
    `?` itself.
    """
    decoded, index = bytearray(), 0
    while index < len(text):
        char = text[index]
        if char == "_":
            decoded.append(ord(" "))
        elif char == "=":
            digits = text[index + 1 : index + 3]
            if len(digits) != 2 or not all(
                d in "0123456789abcdefABCDEF" for d in digits
            ):
                raise EncodingError("invalid Q escape")
            decoded.append(int(digits, 16))
            index += 2
        elif "!" <= char <= "~" and char != "?":
            decoded.append(ord(char))
        else:
            raise EncodingError(f"invalid Q character: {char!r}")
        index += 1
    return bytes(decoded)


# The MIME types that a part may have, as the bounty bot allows.
PART_TYPES = ("text/plain", "text/html", "multipart/alternative", "multipart/mixed")


def split_params(value):
    """
    The `;`-separated items of a raw `Content-Type` or `Content-Disposition`
    value, outside double-quoted strings (where `\\` escapes the next
    character), each trimmed: the type, then the parameters.
    """
    items, item, quoted, escaped = [], [], False, False
    for char in value:
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif char == ";" and not quoted:
            items.append("".join(item).strip())
            item = []
            continue
        item.append(char)
    items.append("".join(item).strip())
    return items


def is_filename(param):
    """
    Whether `param` (`name=value`) is a `filename` or `name` parameter, in any
    of its RFC 2231 forms (`name*`, `name*0`, `name*0*`, ...): by its name,
    lowercased, up to the first `*`.
    """
    name = param.partition("=")[0].strip().lower()
    return name.partition("*")[0] in ("filename", "name")


def check_part(part):
    """
    Raises a `ScriptError` if the MIME `part` is not allowed, as the bounty bot
    checks it: it must have at most one `Content-Type` and one
    `Content-Disposition`, a type in `PART_TYPES` (a part without
    `Content-Type` is `text/plain`), no `attachment` disposition, no `filename`
    or `name` parameter in either header, and, if it is a multipart, at least
    one part. The raw headers are used, since the parsed ones turn an invalid
    type into `text/plain` and can miss RFC 2231 file names.
    """
    types = header_values(part, "Content-Type")
    dispositions = header_values(part, "Content-Disposition")
    if len(types) > 1 or len(dispositions) > 1:
        raise common.ScriptError(
            "the email must not have a part with several Content-Type or "
            "Content-Disposition headers"
        )
    ctype, *ctype_params = split_params(types[0]) if types else ["text/plain"]
    disposition, *disposition_params = (
        split_params(dispositions[0]) if dispositions else [""]
    )
    if disposition.lower() == "attachment" or any(
        map(is_filename, ctype_params + disposition_params)
    ):
        raise common.ScriptError("the email must not have attachments")
    if ctype.lower() not in PART_TYPES:
        raise common.ScriptError(
            f"the email must only have text parts ({', '.join(PART_TYPES)}): {ctype}"
        )
    payload = part.get_payload()
    if ctype.lower().startswith("multipart/") and not (
        isinstance(payload, list) and payload
    ):
        raise common.ScriptError(f"the email has a {ctype} part without parts")


def read_sender(message, header):
    """
    The normalized address of the only `header` of `message`, as the bounty bot
    reads `X-Original-Sender`. Once trimmed, the value is a plain address, or
    `display-name <address>` (or `<address>`), whose display name is dropped.
    The display name must not have a special (`()<>[]:;@\\,`) outside quoted
    strings, and the address must pass `common.is_addr_spec` as it is, so
    comments, groups, address lists, quoted local parts and domain literals
    are rejected. Raises a `ScriptError` otherwise.
    """
    values = header_values(message, header)
    if len(values) != 1:
        raise common.ScriptError(f"the email must have exactly one {header} address")
    value = values[0].strip(TRIM)
    address = angle_addr(value[:-1]) if value.endswith(">") else value
    # The parser decodes header bytes as ASCII, with the others escaped, and a
    # non-ASCII address must be UTF-8.
    try:
        address = address.encode("ascii", "surrogateescape").decode("utf-8")
    except (AttributeError, UnicodeError):
        address = None
    if address is None or not common.is_addr_spec(address):
        raise common.ScriptError(
            f"invalid {header} address (it must be a plain address local@domain, "
            f"optionally as Name <local@domain>): {value}"
        )
    return common.normalize_email(address)


def angle_addr(value):
    """
    What follows the first `<` outside quoted strings in `value`, whose `>` is
    already removed, or `None` if the display name before it contains a
    special outside a quoted string, an unterminated quoted string, or no `<`.
    """
    quoted = escaped = False
    for index, char in enumerate(value):
        if quoted and escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif quoted:
            pass
        elif char == "<":
            return value[index + 1 :]
        elif char in "()>[]:;@\\,":
            return None
    return None


def check_headers(message, delivered):
    """
    Raises a `ScriptError` if `message` would be ignored or rejected by the
    bounty bot for its headers: a non-empty `In-Reply-To` (a reply), an
    `Auto-Submitted` keyword (up to the first `;` or `(`) that is neither empty
    nor `no` (automated), or not exactly one well-formed `Message-ID`. A
    message that was not `delivered` through the mailing list, such as a
    draft, may have no `Message-ID`, since the mail client adds it when
    sending, and a note says so instead.
    """
    if any(value.strip(TRIM) for value in header_values(message, "In-Reply-To")):
        raise common.ScriptError(
            "the email has an In-Reply-To header, so the bounty bot treats it as "
            "a reply and ignores it; send the report as a new email instead"
        )
    for value in header_values(message, "Auto-Submitted"):
        keyword = re.split(r"[;(]", value, maxsplit=1)[0].strip(TRIM)
        if keyword and keyword.lower() != "no":
            raise common.ScriptError(
                f"the email is automated (Auto-Submitted: {keyword}), so the "
                "bounty bot ignores it"
            )
    ids = header_values(message, "Message-ID")
    if not ids and not delivered:
        print(
            "note: the email has no Message-ID; the mail client adds one when "
            "sending it",
            file=sys.stderr,
        )
    elif len(ids) != 1 or not is_message_id(ids[0]):
        raise common.ScriptError("the email must have exactly one valid Message-ID")


def is_message_id(value):
    """
    Whether the unfolded `Message-ID` value `value` is, once trimmed, exactly
    `<id>`, where `id` is printable ASCII without `<`, `>` or whitespace, with
    exactly one `@` that has at least one character on each side.
    """
    value = value.strip(TRIM)
    if not (value.startswith("<") and value.endswith(">")):
        return False
    id = value[1:-1]
    local, _, domain = id.partition("@")
    return (
        all("!" <= char <= "~" and char not in "<>" for char in id)
        and id.count("@") == 1
        and bool(local)
        and bool(domain)
    )


def read_submission(path, sender_header="From"):
    """
    The normalized email (the `sender_header` address) and subject of the
    submission email at `path`. Raises a `ScriptError` if the email is not a
    valid submission, as the bounty bot checks it:

    - it must be a new email, not automated, with one valid Message-ID
      (`check_headers`; a draft may have none, but an email delivered through
      the mailing list, read with `sender_header` `X-Original-Sender`, may not);
    - it must have exactly one `sender_header` address (`read_sender`);
    - it must have exactly one `Subject`, which once decoded
      (`decode_subject`) follows the submission rules
      (`common.normalize_subject`);
    - it must not have attachments or parts other than text (`check_part`).
    """
    with open(path, "rb") as file:
        message = BytesParser(policy=POLICY).parse(file)

    check_headers(message, delivered=sender_header == ORIGINAL_SENDER)
    email = read_sender(message, sender_header)

    # The subject is decoded from the raw header, as the bounty bot does,
    # instead of with the policy's more lenient decoding.
    subjects = header_values(message, "Subject")
    if len(subjects) != 1:
        raise common.ScriptError("the email must have exactly one Subject")
    try:
        subject = decode_subject(subjects[0])
    except EncodingError as error:
        raise common.ScriptError(
            f"the subject's encoding is not supported ({error}); only RFC 2047 "
            "encoded words =?charset?B|Q?text?= in us-ascii, utf-8 or iso-8859-1, "
            "separated by spaces, are decoded"
        ) from None

    for part in message.walk():
        check_part(part)

    try:
        subject = common.normalize_subject(subject)
    except ValueError as error:
        raise common.ScriptError(error) from None
    return email, subject


def main(argv=None):
    parser = common.parser("Compute the submission hash of a submission email.")
    parser.add_argument("eml", type=Path, help="the submission email (.eml file)")
    parser.add_argument(
        "--owner",
        type=common.parse_address,
        help="the Safe that posted the bond, to also compute the bond ID",
    )
    parser.add_argument(
        "--original-sender",
        dest="sender_header",
        action="store_const",
        const=ORIGINAL_SENDER,
        default="From",
        help=f"take the email from the {ORIGINAL_SENDER} header instead of From, "
        "for emails received through the bug bounty mailing list",
    )
    args = parser.parse_args(argv)

    email, subject = read_submission(args.eml, args.sender_header)
    if common.email_needs_warning(email):
        print(common.EMAIL_WARNING, file=sys.stderr)
    submission = common.compute_submission_hash(email, subject)

    print(f"Email:           {email}")
    print(f"Subject:         {subject}")
    print(f"Submission hash: {HexBytes(submission).to_0x_hex()}")
    if args.owner is not None:
        address = common.bond_address(args)
        bond_id = common.compute_bond_id(args.chain_id, address, args.owner, submission)
        print(f"Bond ID:         {HexBytes(bond_id).to_0x_hex()}")
        print(f"BountyBond:      {address} on chain ID {args.chain_id}")
        print(f"Owner:           {args.owner}")


if __name__ == "__main__":
    common.run(main)
