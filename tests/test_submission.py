"""Submission schema validation, signed Issue import, and JS-to-Python publication tests."""
import base64
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from scripts import import_completed_submission as importer
from scripts.build import excerpt, parse, render
from scripts.submission_schema import SCHEMA, validate_fields

ROOT = Path(__file__).resolve().parents[1]
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()

NODE_SIGN_SCRIPT = """
import { generateKeyPairSync, webcrypto } from 'node:crypto';
import { validate, issueFor } from './worker/src/index.js';
const { privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
const pem = privateKey.export({ type: 'pkcs8', format: 'pem' });
const key = await webcrypto.subtle.importKey('pkcs8', privateKey.export({ type: 'pkcs8', format: 'der' }),
  { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }, false, ['sign']);
const record = validate({ ...JSON.parse(process.argv[1]), turnstileToken: 'test-only' });
const issue = await issueFor(record, key);
console.log(JSON.stringify({ pem, issue: { ...issue, labels: issue.labels.map(name => ({ name })) } }));
"""


def sample_record():
    return dict(
        version=1,
        author="Alex <script>",
        campus="gz",
        year="2024",
        term="fall",
        degree="MPhil",
        field="AI & Robotics",
        category="research",
        destination="Example Lab",
        body="## Preparation\n\nActual Markdown **experience**.\n\n## Advice\n\nUseful advice.",
        contact=[dict(type="Email", value="contact-unique@example.com")],
    )


def signed_event():
    record = {
        "version": 1, "category": "career", "author": "张同学 / Alex", "year": "2026",
        "term": "fall", "campus": "gz", "degree": "MPhil", "field": "某专业",
        "destination": "某企业", "body": "## 我的经历 / My journey\n\n具体经历。Lessons learned.",
        "contact": [],
    }
    payload = base64.urlsafe_b64encode(json.dumps(record, ensure_ascii=False).encode()).decode().rstrip("=")
    signature = KEY.sign(importer.SIGNING_CONTEXT + payload.encode(), padding.PKCS1v15(), hashes.SHA256())
    signed = base64.urlsafe_b64encode(signature).decode().rstrip("=")
    issue = {
        "number": 57,
        "title": "[飞跃手册投稿] [职业发展] 张同学 / Alex · 某企业",
        "state_reason": "completed",
        "closed_at": "2026-11-25T00:00:00Z",
        "labels": [{"name": "submission:pending"}],
        "body": "### 经历\n\n<!-- hkust-submission-v2:" + payload + ":" + signed + " -->",
    }
    return {
        "action": "closed",
        "sender": {"login": "reviewer"},
        "repository": {"full_name": "HKUST-Feiyue/HKUST-Feiyue"},
        "issue": issue,
    }


class SubmissionSchemaTests(unittest.TestCase):
    def test_contact_rows_normalize_and_reject_invalid(self):
        value = sample_record()
        value["contact"] = [{"type": " ", "value": ""}, {"type": " 微信 ", "value": " id "}, {"type": "Email", "value": "a@example.com"}]
        self.assertEqual(validate_fields(value)["contact"], [{"type": "微信", "value": "id"}, {"type": "Email", "value": "a@example.com"}])
        value.pop("contact")
        self.assertEqual(validate_fields(value)["contact"], [])
        for contacts in ("text", {}, [dict(type="Email", value="")], [dict(type="", value="id")],
                         [dict(type="a", value="x", extra="z")], [dict(type="a", value="\x00")],
                         [dict(type="a", value="x" * 501)], [dict(type="a", value="b")] * 11):
            with self.subTest(contacts=contacts), self.assertRaises(ValueError):
                validate_fields(dict(sample_record(), contact=contacts))

    def test_required_fields_and_enums(self):
        value = sample_record()
        for field in SCHEMA["fields"]:
            if field["required"]:
                with self.subTest(missing=field["name"]), self.assertRaises(ValueError):
                    validate_fields({k: v for k, v in value.items() if k != field["name"]})
            for option in field.get("options", []):
                self.assertEqual(validate_fields(dict(value, **{field["name"]: option["value"]}))[field["name"]], option["value"])
        for name, item in (("year", 2024), ("year", "24"), ("campus", "other"), ("degree", "Bachelor"), ("category", "legacy")):
            with self.subTest(name=name, item=item), self.assertRaises(ValueError):
                validate_fields(dict(value, **{name: item}))


class SubmissionPublicationTests(unittest.TestCase):
    def test_import_idempotent_and_preserves_content(self):
        event = signed_event()
        with tempfile.TemporaryDirectory() as directory:
            path, created = importer.import_event(event, Path(directory), PEM)
            self.assertTrue(created)
            self.assertEqual(path.name, "issue-57.md")
            text = path.read_text(encoding="utf-8")
            self.assertIn("source_issue: 57", text)
            self.assertIn("campus: gz", text)
            self.assertIn("## 我的经历 / My journey", text)
            self.assertFalse(importer.import_event(event, Path(directory), PEM)[1])

    def test_rejects_uncompleted_wrong_repo_and_tampered_issues(self):
        for edit in (
            lambda x: x.update(action="reopened"),
            lambda x: x["issue"].update(state_reason="not_planned"),
            lambda x: x["repository"].update(full_name="other/repo"),
            lambda x: x["issue"].update(title="not a submission"),
            lambda x: x["issue"].update(labels=[]),
            lambda x: x["issue"].update(body="invalid"),
        ):
            event = signed_event()
            edit(event)
            with self.subTest(event=event), self.assertRaises(ValueError):
                with tempfile.TemporaryDirectory() as directory:
                    importer.import_event(event, Path(directory), PEM)

        for tamper in (
            lambda issue: issue.update(title=issue["title"].replace("某企业", "其它企业")),
            lambda issue: issue.update(body=issue["body"] + "\n" + issue["body"]),
            lambda issue: issue.update(body=issue["body"].replace("v2:", "v2:A")),
            lambda issue: issue.update(body=issue["body"].replace(" -->", "A -->")),
        ):
            event = signed_event()
            tamper(event["issue"])
            with self.assertRaises(ValueError):
                importer.decode_issue(event["issue"], PEM)

    def test_worker_signature_import_and_build_end_to_end(self):
        for category in SCHEMA["categories"]:
            value = dict(sample_record(), category=category["id"])
            generated = json.loads(subprocess.check_output(
                ["node", "--input-type=module", "-e", NODE_SIGN_SCRIPT, json.dumps(value)],
                cwd=ROOT, text=True, encoding="utf-8",
            ))
            issue = dict(generated["issue"], number=57, state_reason="completed", closed_at="2026-11-25T00:00:00Z")
            event = dict(action="closed", repository={"full_name": "HKUST-Feiyue/HKUST-Feiyue"}, issue=issue)
            with tempfile.TemporaryDirectory() as directory:
                target, created = importer.import_event(event, Path(directory), generated["pem"])
                self.assertTrue(created)
                meta, body = parse(target)
                self.assertEqual(meta["published_at"], issue["closed_at"])
                self.assertEqual(meta["contact"], value["contact"])
                page = render(meta, body, "articles/issue-57.html")
                self.assertIn("2024 Fall", page)
                self.assertRegex(page, r'<aside\b(?=[^>]*article-contact)(?=[^>]*data-pagefind-ignore)[^>]*>')
                self.assertIn('data-copy="contact-unique@example.com"', page)
                self.assertRegex(page, r'<h1\b[^>]*>Example Lab</h1>')
                self.assertRegex(page, r'<p\b[^>]*>Alex &lt;script&gt; · 2024 Fall</p>')
                self.assertNotIn("contact-unique", excerpt(body))
                self.assertFalse(importer.import_event(event, Path(directory), generated["pem"])[1])


if __name__ == "__main__":
    unittest.main()
