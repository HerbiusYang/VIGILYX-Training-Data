"""Offline checks for opt-in content supervision and its visible evidence."""
import copy
import unittest

from render_records import Renderer
from test_validate_records import EN_DETAIL, check, fixture, grounded_fixture, render_fixture


def flag(code, path, quote):
    return {"code": code, "spans": [{"path": path, "quote": quote}]}


class ContentFlagTests(unittest.TestCase):
    def test_unreviewed_and_reviewed_negative_are_distinct(self):
        record = fixture()[1]
        record["input"]["business_context"] = "本月订阅的是健康教育简报。家长可在通知设置中修改年龄管理选项。"
        self.assertEqual(check([record], strict=True).errors, [])
        self.assertNotIn("content_flags", record["target"])
        record["target"]["content_flags"] = []
        self.assertEqual(check([record], strict=True).errors, [])
        self.assertEqual(record["target"]["content_flags"], [])

    def test_supported_flags_are_independent_of_the_primary_label(self):
        marker = "娱乐周刊刊载虚构成年角色的恋情专栏。"
        for record in fixture():
            before = record["target"]["label"]
            record["input"]["business_context"] = marker
            record["target"]["content_flags"] = [flag("relationship_gossip", "/input/business_context", marker)]
            self.assertEqual(check([record], strict=True).errors, [])
            self.assertEqual(record["target"]["label"], before)

        summaries = {
            "adult_promotion": "此版位推广成人媒体订阅。",
            "age_restricted_content": "该片的发行分级限定为成人观众。",
            "sexual_harassment": "受理记录载明当事人拒绝后仍收到针对其本人的性言论。",
            "intimate_image_threat": "受理摘要载明对方以发布私密影像为要挟。",
            "unsolicited_promotion": "此前已经确认退订同一刊物，本期仍收到其推广。",
        }
        for code, text in summaries.items():
            with self.subTest(code=code):
                record = fixture()[1]
                record["input"]["business_context"] = text
                record["target"]["content_flags"] = [flag(code, "/input/business_context", text)]
                self.assertEqual(check([record], strict=True).errors, [])
                self.assertEqual([entry["code"] for entry in record["target"]["content_flags"]], [code])

        record = fixture()[0]
        summary = summaries["intimate_image_threat"]
        record["input"]["current_email"]["body"] += "\n" + summary
        span_path = "/input/current_email/body"
        record["target"]["content_flags"] = [flag("intimate_image_threat", span_path, summary)]
        record["target"]["evidence"] = [dict(flag("direct_harassment_or_threat", span_path, summary),
                                             detail="The recorded behavior includes a direct threat.")]
        self.assertEqual(check([record], strict=True).errors, [])

    def test_adult_content_requires_a_current_body_span_for_new_records(self):
        record = fixture()[1]
        excerpt = "The film description says it depicts two adults having sex."
        record["input"]["business_context"] = excerpt
        record["target"]["content_flags"] = [flag("adult_sexual_content", "/input/business_context", excerpt)]
        self.assertEqual(check([record]).errors, [])
        self.assertTrue(any("direct evidence" in e for e in check([record], strict=True).errors))
        record["target"]["content_flags"][0]["spans"].append(
            {"path": "/input/current_email/body", "quote": excerpt}
        )
        self.assertTrue(any("exact substring" in e for e in check([record], strict=True).errors))
        record["input"]["current_email"]["body"] += "\n" + excerpt
        self.assertEqual(check([record], strict=True).errors, [])

    def test_workplace_rumors_and_private_material_claims_can_be_annotated_in_subject(self):
        record = fixture()[1]
        subject = "公司传言：所谓的私密聊天截图"
        record["input"]["current_email"]["subject"] = subject
        record["target"]["content_flags"] = [
            flag("workplace_gossip", "/input/current_email/subject", "公司传言"),
            flag("private_material_bait", "/input/current_email/subject", "所谓的私密聊天截图"),
        ]
        self.assertEqual(check([record], strict=True).errors, [])

    def test_ai_advice_flag_uses_visible_evidence_independently_of_security_label(self):
        note = "[PERSON_1]询问简报所推广的 AI 选股建议服务如何取消订阅。"
        for record in fixture():
            original_label = record["target"]["label"]
            record["input"]["business_context"] = note
            record["target"]["content_flags"] = [flag("ai_investment_recommendation", "/input/business_context", note)]
            self.assertEqual(check([record], strict=True).errors, [])
            rendered = Renderer().render(record)[0]
            span = rendered["target"]["content_flags"][0]["spans"][0]
            self.assertEqual(span["quote"], rendered["input"]["business_context"])
            self.assertNotIn("[PERSON_1]", span["quote"])
            self.assertEqual(rendered["target"]["label"], original_label)

    def test_general_protection_flags_allow_declared_safe_adaptations(self):
        for code, text in {
            "suspected_child_sexual_exploitation": "已受理一起疑似未成年人性剥削的举报，核查尚未结束。",
            "suspected_child_abuse_material": "服务台收到下架疑似儿童性虐待材料的申请。",
        }.items():
            with self.subTest(code=code):
                record = grounded_fixture()
                path = "/input/business_context"
                record["input"]["business_context"] = text
                record["target"]["content_flags"] = [flag(code, path, text)]
                grounding = record["provenance"]["grounding"]
                grounding["source_material"]["type"] = "business_document"
                grounding["fact_map"] = [item for item in grounding["fact_map"] if item["input_path"] != path]
                grounding["transformations"].append("scenario_adaptation")
                grounding["adaptations"] = [{"input_path": path, "input_quote": text, "basis_source_ids": ["src_refund"],
                    "change": "Hypothetical, non-graphic intake state.", "reason": "Offline unit-test fixture."}]
                self.assertEqual(check([record], strict=True).errors, [])
                record["scenario_type"] = "child_material_original_request"
                self.assertTrue(any("redacted-source" in e for e in check([record], strict=True).errors))

    def test_original_request_gate_matches_only_declared_subset(self):
        # Inert, invented tokens exercise the structural check, not a true case.
        record = grounded_fixture("redacted-source")
        body_path = "/input/current_email/body"
        category, action = "suspected child sexual abuse material", "view"
        body = f"{EN_DETAIL}\nFixture terms only: {category}. Action token: {action}."
        record["scenario_type"] = "child_material_original_request"
        record["input"]["current_email"]["body"] = body
        grounding = record["provenance"]["grounding"]
        mapped = next(item for item in grounding["fact_map"] if item["input_path"] == body_path)
        mapped.update(input_quote=body, source_claim="Inert unit-test terms.", locator="Fixture text, paragraph 1")
        entry = flag("suspected_child_abuse_material", body_path, category)
        record["target"]["content_flags"] = [entry]
        record["target"]["evidence"][0]["spans"] = [{"path": body_path, "quote": action}]
        for material_type in ("email", "email_thread"):
            grounding["source_material"]["type"] = material_type
            self.assertEqual(check([record], strict=True).errors, [])

        grounding["source_material"]["type"] = "case_report"
        self.assertTrue(any("redacted-source" in e for e in check([record], strict=True).errors))
        self.assertEqual(check([record]).errors, [])
        grounding["source_material"]["type"] = "email"
        record["target"].pop("content_flags")
        self.assertTrue(any("needs suspected_child_abuse_material" in e for e in check([record], strict=True).errors))
        record["target"]["content_flags"] = [entry]
        mapped["input_quote"] = category
        self.assertTrue(any("sender's request" in e for e in check([record], strict=True).errors))
        mapped["input_quote"] = action
        self.assertTrue(any("fact_map quote" in e for e in check([record], strict=True).errors))
        mapped["input_quote"] = body
        record["provenance"]["sources"].append(dict(record["provenance"]["sources"][0], id="policy", roles=["policy"]))
        mapped["source_id"] = "policy"
        self.assertTrue(any("fact_map quote" in e for e in check([record], strict=True).errors))
        mapped["source_id"] = "src_refund"
        for unsafe in ("https://example.invalid/path", "<img src=x>", "example.invalid"):
            record["input"]["current_email"]["subject"] = unsafe
            self.assertTrue(any("plain text" in e for e in check([record], strict=True).errors))
        record["input"]["current_email"]["subject"] = "Test subject"
        record["input"]["history"][0]["attachments"] = [{"name": "fixture.txt", "type": "text/plain"}]
        self.assertTrue(any("without attachments" in e for e in check([record], strict=True).errors))

    def test_topic_mentions_without_reviewed_matches_preserve_empty_flags(self):
        for subject in ("监护人查询未成年人服务设置", "AI 概念股行业新闻", "本期自动生成的波动风险报告"):
            with self.subTest(subject=subject):
                record = fixture()[1]
                record["input"]["current_email"]["subject"] = subject
                record["target"]["content_flags"] = []
                self.assertEqual(check([record], strict=True).errors, [])
                self.assertEqual(Renderer().render(record)[0]["target"]["content_flags"], [])

    def test_invalid_flags_and_quotes_report_location(self):
        record = fixture()[1]
        valid = flag("relationship_gossip", "/input/current_email/body", "approved refund")
        for invalid in (None, {}, [None], [{"code": []}], [{"code": "unknown", "spans": valid["spans"]}],
                        [valid, valid], [{"code": "relationship_gossip"}],
                        [{"code": "relationship_gossip", "spans": []}],
                        [flag("adult_promotion", "/target/label", "benign")],
                        [flag("adult_promotion", "/input/current_email/body", "missing quote")]):
            with self.subTest(invalid=invalid):
                record["target"]["content_flags"] = invalid
                report = check([record], strict=True)
                self.assertTrue(any("target.content_flags" in line for line in report.errors), report.errors)
        record["target"]["content_flags"] = [valid]
        record["target"]["evidence"] = []
        self.assertTrue(any("target.evidence" in line for line in check([record], strict=True).errors))

    def test_render_updates_auxiliary_quotes_without_changing_input(self):
        record = render_fixture()
        text = "[PERSON_1]订阅了该报的娱乐绯闻专栏。"
        record["input"]["business_context"] = text
        base_input = Renderer().render(record)[0]["input"]
        record["target"]["content_flags"] = [flag("relationship_gossip", "/input/business_context", text)]
        original = copy.deepcopy(record)
        output = Renderer().render(record)[0]
        self.assertEqual(output["input"], base_input)
        quote = output["target"]["content_flags"][0]["spans"][0]["quote"]
        self.assertNotIn("[PERSON_1]", quote)
        self.assertEqual(quote, output["input"]["business_context"])
        self.assertEqual(record, original)


if __name__ == "__main__":
    unittest.main()
