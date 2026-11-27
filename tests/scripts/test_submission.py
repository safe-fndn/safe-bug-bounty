from email import policy
from email.message import EmailMessage
from pathlib import Path

import pytest
from hexbytes import HexBytes

import bond
import common
import submission

EMAIL = "alice@example.com"
SUBJECT = "Reentrancy in Vault.withdraw"
OWNER = "0x0000000000000000000000000000000000005afe"

# A submission email as the bug bounty mailing list delivers it, with LF line
# endings. The bounty bot's test vectors are generated from it by replacing its
# `Subject`, so it must stay a valid submission.
GROUP = Path(__file__).parent / "fixtures" / "group.eml"
GROUP_SUBJECT = "Subject: Synthetic finding\n"


def printed(output, label):
    """The value printed after `label:`."""
    return output.split(f"{label}:")[1].split()[0]


def message(sender="Alice <Alice@Example.COM>", subject=SUBJECT, body="Details."):
    """A plain text submission email."""
    message = EmailMessage()
    message["From"] = sender
    message["To"] = "bounty@example.org"
    message["Subject"] = subject
    message.set_content(body)
    return message


@pytest.fixture
def eml(tmp_path):
    """A function that writes an email (a message or raw bytes) to a file."""

    def write(email):
        path = tmp_path / "submission.eml"
        path.write_bytes(email if isinstance(email, bytes) else bytes(email))
        return path

    return write


def test_read_submission(eml):
    assert submission.read_submission(eml(message())) == (EMAIL, SUBJECT)


def test_read_submission_trims_subject(eml):
    path = eml(message(subject=f"  {SUBJECT} "))
    assert submission.read_submission(path) == (EMAIL, SUBJECT)


def test_read_submission_unfolds_subject(eml):
    raw = (
        f"From: {EMAIL}\r\n"
        "Subject: Reentrancy in Vault.withdraw allows draining\r\n"
        " all deposits\r\n"
        "\r\n"
        "Details.\r\n"
    ).encode()
    _, subject = submission.read_submission(eml(raw))
    assert subject == "Reentrancy in Vault.withdraw allows draining all deposits"


def test_read_submission_multipart_alternative(eml):
    email = message()
    email.add_alternative("<p>Details.</p>", subtype="html")
    assert submission.read_submission(eml(email)) == (EMAIL, SUBJECT)


@pytest.mark.parametrize(
    "sender",
    [
        "",
        "Alice",
        f"{EMAIL}, bob@example.com",
        "Team: alice@example.com, bob@example.com;",
    ],
)
def test_read_submission_rejects_from(eml, sender):
    with pytest.raises(common.ScriptError, match="From"):
        submission.read_submission(eml(message(sender=sender)))


def test_read_submission_rejects_multiple_from(eml):
    raw = f"From: {EMAIL}\r\nFrom: bob@example.com\r\nSubject: {SUBJECT}\r\n\r\nx\r\n"
    with pytest.raises(common.ScriptError, match="From"):
        submission.read_submission(eml(raw.encode()))


def test_read_submission_rejects_missing_subject(eml):
    email = message()
    del email["Subject"]
    with pytest.raises(common.ScriptError, match="Subject"):
        submission.read_submission(eml(email))


def test_read_submission_rejects_multiple_subjects(eml):
    raw = f"From: {EMAIL}\r\nSubject: {SUBJECT}\r\nSubject: Another\r\n\r\nx\r\n"
    with pytest.raises(common.ScriptError, match="Subject"):
        submission.read_submission(eml(raw.encode()))


@pytest.mark.parametrize("subject", ["", "   ", "Réentrancy", "Tab\there"])
def test_read_submission_rejects_subject(eml, subject):
    with pytest.raises(common.ScriptError, match="subject"):
        submission.read_submission(eml(message(subject=subject)))


def test_read_submission_rejects_encoded_non_ascii_subject(eml):
    raw = f"From: {EMAIL}\r\nSubject: =?UTF-8?B?UsOpZW50cmFuY3k=?=\r\n\r\nx\r\n"
    with pytest.raises(common.ScriptError, match="printable ASCII"):
        submission.read_submission(eml(raw.encode()))


def test_read_submission_rejects_attachment(eml):
    email = message()
    email.add_attachment("PoC", filename="poc.txt")
    with pytest.raises(common.ScriptError, match="attachments"):
        submission.read_submission(eml(email))


def test_read_submission_rejects_inline_image(eml):
    email = message()
    email.add_related(b"\x89PNG", maintype="image", subtype="png")
    with pytest.raises(common.ScriptError, match="multipart/related"):
        submission.read_submission(eml(email))


def test_read_submission_multipart_mixed_footer(eml):
    email = message()
    email.add_alternative("<p>Details.</p>", subtype="html")
    email.make_mixed()
    email.attach(EmailMessage())
    email.get_payload()[1].set_content("-- \nA footer.")
    assert submission.read_submission(eml(email)) == (EMAIL, SUBJECT)


def mime(body, headers=""):
    """A raw email with `body` (a MIME entity: its headers and body)."""
    return f"From: {EMAIL}\nSubject: {SUBJECT}\n{headers}{body}".encode()


def multipart(subtype, *parts):
    """A raw `multipart/<subtype>` entity of the raw entities `parts`."""
    body = "".join(f"--b\n{part}" for part in parts)
    return f'Content-Type: multipart/{subtype}; boundary="b"\n\n{body}--b--\n'


TEXT = "Content-Type: text/plain\n\nDetails.\n"


def with_text(part):
    """A `multipart/mixed` entity of a text part and `part`."""
    return multipart("mixed", TEXT, part)


def test_read_submission_part_without_content_type(eml):
    path = eml(mime(with_text("\nMore details.\n")))
    assert submission.read_submission(path) == (EMAIL, SUBJECT)


@pytest.mark.parametrize(
    "entity, match",
    [
        (
            with_text("Content-Type: text/calendar\n\nBEGIN:VCALENDAR\n"),
            "text/calendar",
        ),
        (multipart("signed", TEXT, TEXT), "multipart/signed"),
        (multipart("report", TEXT, TEXT), "multipart/report"),
        (
            with_text(f"Content-Type: message/rfc822\n\nSubject: Forwarded\n{TEXT}"),
            "message/rfc822",
        ),
        ("Content-Type: application/pdf\n\nJVBERi0=\n", "application/pdf"),
        ("Content-Type: garbage\n\nDetails.\n", "garbage"),
        ("Content-Type:\n\nDetails.\n", "text parts"),
        (
            with_text(
                "Content-Type: text/plain\n"
                'Content-Disposition: attachment; filename="poc.txt"\n\nPoC\n'
            ),
            "attachments",
        ),
        (with_text("Content-Disposition: ATTACHMENT\n\nPoC\n"), "attachments"),
        (
            with_text("Content-Disposition: inline; filename*=utf-8''poc.txt\n\nPoC\n"),
            "attachments",
        ),
        (
            with_text("Content-Type: text/plain; name*0*=x-unknown''poc\n\nPoC\n"),
            "attachments",
        ),
        (
            with_text('Content-Type: text/plain; Name*0="poc"; name*1=".txt"\n\nPoC\n'),
            "attachments",
        ),
        (with_text('Content-Type: text/plain; filename="x"\n\nPoC\n'), "attachments"),
        (
            with_text('Content-Disposition: inline; filename="x"\n\nPoC\n'),
            "attachments",
        ),
        (
            with_text("Content-Type: text/plain\nContent-Type: text/plain\n\nMore.\n"),
            "several",
        ),
        (
            with_text(
                "Content-Disposition: inline\nContent-Disposition: inline\n\nMore.\n"
            ),
            "several",
        ),
        ("Content-Type: multipart/mixed\n\n--b\nDetails.\n--b--\n", "without parts"),
        (
            'Content-Type: multipart/mixed; boundary="b"\n\nDetails.\n',
            "without parts",
        ),
    ],
)
def test_read_submission_rejects_part(eml, entity, match):
    with pytest.raises(common.ScriptError, match=match):
        submission.read_submission(eml(mime(entity)))


def test_read_submission_group(eml):
    path = eml(GROUP.read_bytes())
    result = submission.read_submission(str(path), submission.ORIGINAL_SENDER)
    assert result == ("alice@example.org", "Synthetic finding")


# The cases of the bounty bot's subject test vectors
# (`crates/bot/tests/vectors/subjects.py` in bounty-bot): the values of the
# `Subject` headers that replace that of `GROUP`, and the subject that the bot
# accepts, or `None` if it rejects them.
SUBJECT_CASES = [
    ("plain", ["Synthetic finding"], "Synthetic finding"),
    ("surrounding whitespace", [" \t Synthetic finding \t"], "Synthetic finding"),
    ("inner tab", ["Synthetic \t finding"], None),
    ("missing", [], None),
    ("duplicate", ["Synthetic finding", "Synthetic finding"], None),
    ("empty", [""], None),
    ("folded", ["Synthetic\n finding"], "Synthetic finding"),
    ("folded with a tab", ["Synthetic\n\tfinding"], None),
    ("B", ["=?utf-8?B?U3ludGhldGljIGZpbmRpbmc=?="], "Synthetic finding"),
    ("B, no padding", ["=?utf-8?B?U3ludGhldGljIGZpbmRpbmdz?="], "Synthetic findings"),
    (
        "B, two padding characters",
        ["=?utf-8?B?U3ludGhldGljIGZpbmRpbmdzIQ==?="],
        "Synthetic findings!",
    ),
    ("Q", ["=?utf-8?Q?Synthetic_finding?="], "Synthetic finding"),
    (
        "Q with escapes",
        ["=?utf-8?Q?Synthetic=20finding=3F=3d?="],
        "Synthetic finding?=",
    ),
    ("us-ascii", ["=?us-ascii?q?Synthetic_finding?="], "Synthetic finding"),
    ("iso-8859-1", ["=?iso-8859-1?b?U3ludGhldGljIGZpbmRpbmc=?="], "Synthetic finding"),
    ("uppercase charset", ["=?UTF-8?Q?Synthetic_finding?="], "Synthetic finding"),
    (
        "mixed case charset",
        ["=?Us-Ascii?b?U3ludGhldGljIGZpbmRpbmc=?="],
        "Synthetic finding",
    ),
    (
        "adjacent",
        ["=?utf-8?q?Synthetic_?= \t =?utf-8?b?ZmluZGluZw==?="],
        "Synthetic finding",
    ),
    (
        "adjacent, folded",
        ["=?utf-8?q?Synthetic_?=\n =?utf-8?q?finding?="],
        "Synthetic finding",
    ),
    (
        "mixed with plain text",
        ["Re:  =?utf-8?q?Synthetic?=  finding"],
        "Re:  Synthetic  finding",
    ),
    (
        "encoded whitespace trimmed",
        ["=?utf-8?q?_Synthetic_finding_?="],
        "Synthetic finding",
    ),
    ("encoded empty", ["=?utf-8?q?_?="], None),
    ("empty encoded text", ["=?utf-8?q??= Synthetic finding"], None),
    ("B without padding", ["=?utf-8?b?U3ludGhldGljIGZpbmRpbmc?="], None),
    ("B with a bad character", ["=?utf-8?b?U3ludGhldGljIGZpbmRpbmc!?="], None),
    ("B with non-zero padding bits", ["=?utf-8?b?U3ludGhldGljIGZpbmRpbmd=?="], None),
    ("Q with a bad escape", ["=?utf-8?q?Synthetic=2xfinding?="], None),
    ("Q with a space", ["=?utf-8?q?Synthetic finding?="], None),
    ("unterminated", ["=?utf-8?q?Synthetic_finding"], None),
    ("unknown charset", ["=?windows-1252?q?Synthetic_finding?="], None),
    ("charset with a language", ["=?utf-8*en?q?Synthetic_finding?="], None),
    ("unknown encoding", ["=?utf-8?x?Synthetic_finding?="], None),
    ("encoded word inside a word", ["Re:=?utf-8?q?Synthetic?= finding"], None),
    ("text after an encoded word", ["=?utf-8?q?Synthetic?=_finding"], None),
    (
        "adjacent without whitespace",
        ["=?utf-8?q?Synthetic_?==?utf-8?q?finding?="],
        None,
    ),
    ("plain =?", ["Synthetic =? finding"], None),
    ("encoded UTF-8", ["=?utf-8?q?Synth=C3=A9tic_finding?="], None),
    ("encoded ISO-8859-1", ["=?iso-8859-1?q?Synth=E9tic_finding?="], None),
    ("raw UTF-8", ["Synthétic finding"], None),
    ("control character", ["Synthetic\x01finding"], None),
    ("DEL", ["Synthetic\x7ffinding"], None),
    ("encoded control character", ["=?utf-8?q?Synthetic=01finding?="], None),
    ("encoded line break", ["=?utf-8?b?U3ludGhldGljCmZpbmRpbmc=?="], None),
]


@pytest.mark.parametrize(
    "values, expected",
    [case[1:] for case in SUBJECT_CASES],
    ids=[case[0] for case in SUBJECT_CASES],
)
def test_read_submission_subject_vectors(eml, values, expected):
    fixture = GROUP.read_text()
    raw = fixture.replace(GROUP_SUBJECT, "".join(f"Subject: {v}\n" for v in values))
    path = str(eml(raw.encode()))
    if expected is None:
        with pytest.raises(common.ScriptError):
            submission.read_submission(path, submission.ORIGINAL_SENDER)
    else:
        _, subject = submission.read_submission(path, submission.ORIGINAL_SENDER)
        assert subject == expected


def test_read_submission_rejects_unsupported_encoding(eml):
    raw = f"From: {EMAIL}\r\nSubject: =?windows-1252?q?Bug?=\r\n\r\nx\r\n"
    with pytest.raises(common.ScriptError, match="encoding is not supported"):
        submission.read_submission(eml(raw.encode()))


def test_main(eml, capsys):
    submission.main([str(eml(message()))])
    output = capsys.readouterr().out

    hash = common.compute_submission_hash(EMAIL, SUBJECT)
    assert printed(output, "Email") == EMAIL
    assert f"Subject:         {SUBJECT}\n" in output
    assert printed(output, "Submission hash") == HexBytes(hash).to_0x_hex()
    assert "Bond ID" not in output


def test_main_owner_matches_bond(eml, tmp_path, capsys):
    # The bond ID matches the one that `bond` prints for the same submission.
    argv = ["--owner", OWNER, "--email", EMAIL, "--subject", SUBJECT, "--no-salt"]
    bond.main(argv + ["--out", str(tmp_path / "bond.json")])
    bonded = capsys.readouterr().out

    submission.main([str(eml(message())), "--owner", OWNER])
    output = capsys.readouterr().out

    for label in ["Submission hash", "Bond ID", "BountyBond", "Owner"]:
        assert printed(output, label) == printed(bonded, label)


def test_main_error(eml):
    path = eml(message(subject="Réentrancy"))
    with pytest.raises(SystemExit, match="error: the subject is not printable"):
        common.run(lambda: submission.main([str(path)]))


def list_message(original_sender="Alice@Example.COM"):
    """A submission email received through the bug bounty mailing list."""
    email = message(sender="'Alice' via Bounty <bounty@example.org>")
    email["Message-ID"] = "<submission@example.com>"
    if original_sender is not None:
        email["X-Original-Sender"] = original_sender
    return email


def test_read_submission_original_sender(eml):
    path = eml(list_message())
    assert submission.read_submission(path) == ("bounty@example.org", SUBJECT)
    assert submission.read_submission(path, "X-Original-Sender") == (EMAIL, SUBJECT)


def test_read_submission_original_sender_does_not_change_default_policy(eml):
    submission.read_submission(eml(list_message()), "X-Original-Sender")
    header = policy.default.header_factory("X-Original-Sender", EMAIL)
    assert not hasattr(header, "addresses")


@pytest.mark.parametrize("original_sender", [None, "Alice", f"{EMAIL}, bob@x.org"])
def test_read_submission_rejects_original_sender(eml, original_sender):
    path = eml(list_message(original_sender))
    with pytest.raises(common.ScriptError, match="X-Original-Sender"):
        submission.read_submission(path, "X-Original-Sender")


def test_main_original_sender(eml, capsys):
    submission.main([str(eml(list_message())), "--original-sender"])
    output = capsys.readouterr().out

    hash = common.compute_submission_hash(EMAIL, SUBJECT)
    assert printed(output, "Email") == EMAIL
    assert printed(output, "Submission hash") == HexBytes(hash).to_0x_hex()


HEADERS = ["From", submission.ORIGINAL_SENDER]
MESSAGE_ID = "Message-ID: <submission@example.com>\n"


def sender_message(header, *values):
    """A raw email with a `header` for each of `values`, a sender header."""
    senders = "".join(f"{header}: {value}\n" for value in values)
    if header != "From":
        senders += "From: Bounty <bounty@example.org>\n"
    return f"{senders}Subject: {SUBJECT}\n{MESSAGE_ID}\nDetails.\n".encode()


@pytest.mark.parametrize("header", HEADERS)
@pytest.mark.parametrize(
    "value",
    [
        "alice@example.com",
        "Alice <alice@example.com>",
        '"Alice, B." <alice@example.com>',
        '"Alice \\" <x>" <alice@example.com>',
        "=?utf-8?q?Al=C3=AFce?= <alice@example.com>",
        "<alice@example.com>",
        "Alice\n <alice@example.com>",
        "Alice <Alice@Example.COM> \t",
    ],
)
def test_read_submission_sender(eml, header, value):
    path = eml(sender_message(header, value))
    assert submission.read_submission(path, header) == (EMAIL, SUBJECT)


@pytest.mark.parametrize("header", HEADERS)
@pytest.mark.parametrize(
    "values",
    [
        [],
        [EMAIL, EMAIL],
        ["alice@example.com (Alice)"],
        ["Alice (x) <alice@example.com>"],
        ['"a b"@example.com'],
        ["alice@[192.0.2.1]"],
        ["alice@example.com, bob@example.com"],
        ["Team: alice@example.com;"],
        ["Alice <alice@example.com"],
        ['"Alice <alice@example.com>'],
        ["Alice < alice@example.com >"],
        ["Alice <a@b> <alice@example.com>"],
        ["alice"],
    ],
)
def test_read_submission_rejects_sender(eml, header, values):
    path = eml(sender_message(header, *values))
    with pytest.raises(common.ScriptError, match=header):
        submission.read_submission(path, header)


def test_read_submission_rejects_non_utf8_sender(eml):
    raw = f"From: \xe9lodie@example.com\nSubject: {SUBJECT}\n\nx\n".encode("latin-1")
    with pytest.raises(common.ScriptError, match="From"):
        submission.read_submission(eml(raw))


@pytest.mark.parametrize("header", HEADERS)
@pytest.mark.parametrize(
    "address, warns",
    [("élodie@example.com", False), ("\ua7dc@example.org", True)],
)
def test_main_sender_warning(eml, capsys, header, address, warns):
    argv = [str(eml(sender_message(header, f"Name <{address}>")))]
    submission.main(argv + (["--original-sender"] if header != "From" else []))
    output = capsys.readouterr()

    assert printed(output.out, "Email") == address.lower()
    assert ("lowercasing depends on the Unicode version" in output.err) == warns


def headers_message(headers):
    """A raw email delivered through the mailing list, with `headers` added."""
    return (
        f"X-Original-Sender: {EMAIL}\nFrom: {EMAIL}\nSubject: {SUBJECT}\n"
        f"{headers}\nDetails.\n"
    ).encode()


@pytest.mark.parametrize(
    "headers",
    [
        f"In-Reply-To:\n{MESSAGE_ID}",
        f"In-Reply-To: \t\n{MESSAGE_ID}",
        f"References: <original@example.com>\n{MESSAGE_ID}",
        f"Auto-Submitted: no\n{MESSAGE_ID}",
        f"Auto-Submitted: No (comment)\n{MESSAGE_ID}",
        f"Auto-Submitted:\n{MESSAGE_ID}",
        "Message-ID: <a@b>\n",
        "Message-ID:\n <a.b+c@d.example>\n",
        "message-id: <a@b>\n",
    ],
)
def test_read_submission_headers(eml, headers):
    path = eml(headers_message(headers))
    result = submission.read_submission(path, submission.ORIGINAL_SENDER)
    assert result == (EMAIL, SUBJECT)


@pytest.mark.parametrize(
    "headers, match",
    [
        (f"In-Reply-To: <x@example.com>\n{MESSAGE_ID}", "reply"),
        (f"In-Reply-To:\n <x@example.com>\n{MESSAGE_ID}", "reply"),
        (f"Auto-Submitted: auto-replied\n{MESSAGE_ID}", "automated"),
        (f"Auto-Submitted: Auto-Generated; x\n{MESSAGE_ID}", "automated"),
        ("", "Message-ID"),
        ("Message-ID: <a@b>\nMessage-ID: <a@b>\n", "Message-ID"),
        ("Message-ID: a@b\n", "Message-ID"),
        ("Message-ID: <ab>\n", "Message-ID"),
        ("Message-ID: <a@b@c>\n", "Message-ID"),
        ("Message-ID: <@b>\n", "Message-ID"),
        ("Message-ID: <a@>\n", "Message-ID"),
        ("Message-ID: <a b@c>\n", "Message-ID"),
        ("Message-ID: <a@b> (comment)\n", "Message-ID"),
        ("Message-ID: <a@b> <c@d>\n", "Message-ID"),
        ("Message-ID: <é@b>\n", "Message-ID"),
        ("Message-ID: <>\n", "Message-ID"),
    ],
)
def test_read_submission_rejects_headers(eml, headers, match):
    path = eml(headers_message(headers))
    with pytest.raises(common.ScriptError, match=match):
        submission.read_submission(path, submission.ORIGINAL_SENDER)


def test_read_submission_missing_message_id(eml, capsys):
    path = eml(message())
    assert submission.read_submission(path) == (EMAIL, SUBJECT)
    assert "no Message-ID" in capsys.readouterr().err
    path = eml(list_message())
    del_id = path.read_bytes().replace(b"Message-ID: <submission@example.com>\n", b"")
    with pytest.raises(common.ScriptError, match="Message-ID"):
        submission.read_submission(eml(del_id), submission.ORIGINAL_SENDER)
