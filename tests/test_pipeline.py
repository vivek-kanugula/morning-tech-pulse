import datetime
import json
import os
import re
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import main


class TestDeduplicationAndFilters(unittest.TestCase):
    def test_duplicate_breakthrough_catches_unicode_hyphen_and_paraphrase(self):
        history = {
            "delivered_breakthroughs": [
                "AURA: Audio\u2011Driven Streaming Avatar",
                "Security Flaw Allows Unprivileged Users to Hijack TCP Ports on Linux Kernels Since 4.11",
                "Policy-Aware Data Valuation Boosts Autonomous Driving Training",
            ],
            "delivered_urls": [
                "https://huggingface.co/papers/2611.41556",
            ],
        }
        # Exact paper ID via arXiv URL vs Hugging Face URL
        self.assertTrue(
            main.is_duplicate_breakthrough(
                "Completely New Title for Same Paper",
                "https://arxiv.org/abs/2611.41556",
                history,
            )
        )
        # Unicode non-breaking hyphen variant
        self.assertTrue(
            main.is_duplicate_breakthrough(
                "AURA: Audio-driven Streaming Avatar",
                "https://example.com/aura",
                history,
            )
        )
        # Paraphrased duplicate from real delivered_history.json history
        self.assertTrue(
            main.is_duplicate_breakthrough(
                "Linux Kernel 4.11 Vulnerability Allows Unprivileged TCP Port Hijacking",
                "https://example.com/kernel",
                history,
            )
        )
        # Distinct fresh paper should pass
        self.assertFalse(
            main.is_duplicate_breakthrough(
                "Triton 3.2 Compiler Adds Native FP8 Tensor Core Scheduling",
                "https://huggingface.co/papers/2612.99999",
                history,
            )
        )

    def test_repo_quality_filter_blocks_proxies_forks_and_cjk_spam(self):
        bad_repos = [
            {"full_name": "SoliSpirit/v2ray-configs", "description": "Free v2ray proxy nodes updated daily", "fork": False, "archived": False},
            {"full_name": "roosterkid/openproxylist", "description": "Free HTTP/SOCKS5 proxies", "fork": False, "archived": False},
            {"full_name": "someone/forked-repo", "description": "Valid fast distributed cache tool", "fork": True, "archived": False},
            {"full_name": "someone/old-repo", "description": "Valid fast distributed cache tool", "fork": False, "archived": True},
            {"full_name": "someone/cjk-only", "description": "这是一个非常好的开源工具用于代理服务器和网络加速", "fork": False, "archived": False},
        ]
        for r in bad_repos:
            self.assertFalse(main.is_quality_repo(r), f"Expected rejection for {r['full_name']}")

        good_repo = {
            "full_name": "lightpanda-io/browser",
            "description": "Lightpanda: the headless browser designed for AI and automation",
            "fork": False,
            "archived": False,
        }
        self.assertTrue(main.is_quality_repo(good_repo))

    def test_hn_tech_filter(self):
        self.assertFalse(main.is_tech_hn_story("Pill to treat pancreatic cancer hailed as breakthrough", 400))
        self.assertFalse(main.is_tech_hn_story("Toyota, Nissan, and Honda to Standardize Parts", 300))
        self.assertFalse(main.is_tech_hn_story("Matrix Multiplication is O(n^2.25) [pdf]", 450))
        self.assertFalse(main.is_tech_hn_story("Show HN: Tiny tool", 12))
        self.assertTrue(main.is_tech_hn_story("Google launches Gemini Nano Banana 3 for interactive image editing", 210))

    def test_shipped_models_and_rss_feed_filters(self):
        now = datetime.datetime(2026, 12, 10, 8, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
        self.assertTrue(main.is_base_hf_model({
            "id": "Qwen/Qwen4-35B-A3B",
            "likes": 7800,
            "createdAt": "2026-12-03T02:45:46.000Z",
        }, now))
        self.assertFalse(main.is_base_hf_model({
            "id": "unsloth/Qwen4-35B-A3B-GGUF",
            "likes": 3100,
            "createdAt": "2026-12-03T04:11:31.000Z",
        }, now))
        self.assertFalse(main.is_base_hf_model({
            "id": "org/stale-model",
            "likes": 2000,
            "createdAt": "2025-01-01T00:00:00.000Z",
        }, now))

        or_models = [
            {"id": "qwen/qwen4-35b-a3b", "name": "Qwen: Qwen4 35B A3B", "description": "Multimodal model.", "created": int(now.timestamp()) - 86400},
            {"id": "qwen/qwen4-35b-a3b:tee", "name": "Qwen: Qwen4 35B A3B (TEE)", "description": "Duplicate variant.", "created": int(now.timestamp()) - 86400},
            {"id": "~recursive/flint-latest:free", "name": "Redirect", "description": "Alias", "created": int(now.timestamp()) - 86400},
        ]
        parsed_or = main.parse_openrouter_models(or_models, {}, now)
        self.assertEqual(len(parsed_or), 1)
        self.assertEqual(parsed_or[0]["source_org"], "Qwen")
        self.assertEqual(parsed_or[0]["url"], "https://openrouter.ai/qwen/qwen4-35b-a3b")

        rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item><title>Investing in San Francisco</title><link>https://openai.com/pr</link><pubDate>Thu, 10 Dec 2026 15:00:00 GMT</pubDate><description>Charity post.</description></item>
          <item><title>Try Google AI Ultra in Coding Agents</title><link>https://blog.google/coding-agents</link><pubDate>Wed, 09 Dec 2026 22:30:00 +0000</pubDate><description>&lt;p&gt;Developers can now connect Ultra plans to CLI agents.&lt;/p&gt;</description></item>
          <item><title>Very Old Announcement</title><link>https://blog.google/old</link><pubDate>Mon, 01 Jan 2024 10:00:00 +0000</pubDate><description>Old item.</description></item>
        </channel></rss>"""
        parsed_rss = main.parse_rss_feed(rss_xml, "Google AI", {}, now)
        self.assertEqual(len(parsed_rss), 1)
        self.assertEqual(parsed_rss[0]["title"], "Try Google AI Ultra in Coding Agents")
        self.assertNotIn("<p>", parsed_rss[0]["summary"])


class TestCurationAndReconciliation(unittest.TestCase):
    def test_extract_json_strips_think_and_fences(self):
        raw = "<think>planning output</think>\n```json\n{\"breakthroughs\": []}\n```"
        self.assertEqual(main.extract_json_from_llm(raw), {"breakthroughs": []})

    def test_reconcile_grounds_repos_and_pads_to_five(self):
        gh_candidates = [
            {
                "name": f"org/repo-{i}",
                "description": f"High performance tool number {i} for engineers.",
                "stars": f"{1000 + i:,} Stars",
                "url": f"https://github.com/org/repo-{i}",
                "language": "Rust",
            }
            for i in range(6)
        ]
        shipped_models = [
            {
                "title": "Google ships Nano Banana 3",
                "summary": "Google's new interactive image editing model.",
                "source_org": "Google",
                "url": "https://openrouter.ai/google/gemini-nano-banana-3",
            }
        ]
        tech_news = [
            {
                "title": "Meta Is Contributing Velox to the Linux Foundation",
                "summary": "Open-source unified execution engine moves to neutral governance.",
                "source_org": "Meta Engineering",
                "url": "https://engineering.fb.com/velox",
            }
        ]
        llm_data = {
            "breakthroughs": [
                {
                    "headline": "Google Ships Nano Banana 3 for Precision Image Editing",
                    "company": "Google",
                    "content": "Google released Nano Banana 3 with fine-grained visual editing controls for creative apps.",
                    "url": "",
                }
            ],
            "developer_repos": [
                {
                    "name": "org/repo-0",
                    "stars": "999,999 Fake Stars",
                    "language": "FakeLang",
                    "url": "https://evil.example.com",
                    "overview": "Real overview.",
                },
                {
                    "name": "hallucinated/nonexistent",
                    "stars": "50,000 Stars",
                    "language": "Python",
                    "url": "https://github.com/hallucinated/nonexistent",
                    "overview": "Made up.",
                },
            ],
        }
        topic = main.SYSTEM_DESIGN_CURRICULUM[0]
        res = main.reconcile_digest_with_sources(llm_data, shipped_models, tech_news, gh_candidates, [], topic)

        self.assertEqual(len(res["developer_repos"]), 5)
        self.assertEqual(res["developer_repos"][0]["stars"], "1,000 Stars")
        self.assertEqual(res["developer_repos"][0]["url"], "https://github.com/org/repo-0")
        self.assertNotIn("hallucinated/nonexistent", [r["name"] for r in res["developer_repos"]])
        self.assertEqual(res["breakthroughs"][0]["url"], "https://openrouter.ai/google/gemini-nano-banana-3")
        self.assertEqual(res["system_design"]["topic"], topic["topic"])

    def test_groq_failover_handles_json_validate_failed(self):
        valid_payload = json.dumps({
            "breakthroughs": [
                {
                    "headline": f"Test Paper {i}",
                    "company": "Test Lab",
                    "url": f"https://huggingface.co/papers/2612.0000{i}",
                    "content": "Detailed technical explanation describing how the architecture works and improves latency.",
                }
                for i in range(5)
            ],
            "system_design": {
                "topic": main.SYSTEM_DESIGN_CURRICULUM[0]["topic"],
                "fundamental_problem": "Locks and disk bottlenecks degrade throughput under concurrent load.",
                "intuitive_mental_model": "Think of a fast shared counter board consulted before hitting the kitchen.",
                "architecture_flow": "1. Route arrives at gateway. 2. Check cache. 3. Query store on miss.",
                "engineering_tradeoffs": "Balances memory consumption against database load and stale read windows.",
                "production_case_study": "Caffeine cache sustains millions of reads/sec with lock striping.",
                "interview_takeaway": "Combine O(1) hash lookup with doubly linked eviction under read-write locks.",
            },
            "developer_repos": [
                {
                    "name": f"org/repo-{i}",
                    "category": "Developer Tooling",
                    "stars": "1,000 Stars",
                    "language": "Rust",
                    "url": f"https://github.com/org/repo-{i}",
                    "overview": "High-performance tool eliminating boilerplate for distributed service teams.",
                }
                for i in range(5)
            ],
        })
        partial_payload = json.dumps({
            "breakthroughs": [
                {
                    "headline": "Partial Paper",
                    "company": "Test Lab",
                    "url": "https://huggingface.co/papers/2612.00001",
                    "content": "Detailed technical explanation describing how the architecture works.",
                }
            ]
        })
        mock_resp_partial = MagicMock()
        mock_resp_partial.choices = [MagicMock(message=MagicMock(content=partial_payload))]
        mock_resp_valid = MagicMock()
        mock_resp_valid.choices = [MagicMock(message=MagicMock(content=valid_payload))]

        err_resp = MagicMock()
        err_resp.status_code = 400
        bad_req = main.BadRequestError(
            "Error code: 400 - json_validate_failed",
            response=err_resp,
            body={"error": {"code": "json_validate_failed"}},
        )

        with patch.dict(os.environ, {"GROQ_API_KEY": "gsk_test"}):
            with patch("main.time.sleep"):
                with patch("main.Groq") as mock_groq_cls:
                    client_inst = mock_groq_cls.return_value
                    # Attempt 1: BadRequest -> switches off json_mode; Attempt 2: partial JSON -> fails over to model 2!
                    client_inst.chat.completions.create.side_effect = [bad_req, mock_resp_partial, mock_resp_valid]

                    out = main.curate_with_groq(
                        [{"title": "Test Model 0", "summary": "Test", "source_org": "Test Lab", "url": "https://openrouter.ai/test/model-0"}],
                        [],
                        [],
                        [],
                        main.SYSTEM_DESIGN_CURRICULUM[0],
                    )
                    self.assertEqual(len(out["breakthroughs"]), 5)
                    self.assertGreater(len(out["system_design"]["fundamental_problem"]), 30)
                    self.assertEqual(client_inst.chat.completions.create.call_count, 3)
                    second_call_kwargs = client_inst.chat.completions.create.call_args_list[1].kwargs
                    self.assertNotIn("response_format", second_call_kwargs)
                    third_call_kwargs = client_inst.chat.completions.create.call_args_list[2].kwargs
                    self.assertEqual(third_call_kwargs["model"], main.GROQ_MODELS[1])


class TestPDFAndEmailSafety(unittest.TestCase):
    def test_pdf_handles_xml_special_chars_and_stays_3_pages_under_stress(self):
        stress_text = (
            "Service handles A & B payloads where latency < 5ms & throughput > 100k RPS "
            "using lock-free ring buffers — eliminating GC pauses & race conditions. "
        ) * 7
        digest = {
            "breakthroughs": [
                {
                    "headline": f"Breakthrough {i}: C++ & Rust <Zero-Copy> Engine",
                    "company": "Systems & AI Lab",
                    "url": f"https://example.com/paper?id={i}&ref=digest",
                    "content": stress_text,
                }
                for i in range(5)
            ],
            "system_design": {
                "topic": "HLD: Designing Load Balancers & Rate Limiters <10ms>",
                "fundamental_problem": stress_text,
                "intuitive_mental_model": stress_text,
                "architecture_flow": stress_text,
                "engineering_tradeoffs": stress_text,
                "production_case_study": stress_text,
                "interview_takeaway": stress_text,
            },
            "developer_repos": [
                {
                    "name": f"org/tool-{i}",
                    "category": "DevOps & Cloud",
                    "stars": "12,345 Stars",
                    "language": "Rust",
                    "url": f"https://github.com/org/tool-{i}?tab=readme&ref=1",
                    "overview": stress_text[:350],
                }
                for i in range(5)
            ],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_out = os.path.join(tmpdir, "stress_test.pdf")
            main.generate_pdf(digest, output_filename=pdf_out)
            self.assertTrue(os.path.exists(pdf_out))
            with open(pdf_out, "rb") as f:
                pdf_bytes = f.read()
            page_count = len(re.findall(rb"/Type\s*/Page\b", pdf_bytes))
            self.assertEqual(page_count, 3)

    def test_email_dispatch_retries_and_escapes_html(self):
        digest = {
            "breakthroughs": [{"headline": "Test <script>alert(1)</script> & Co"}],
            "system_design": {"topic": "HLD & LLD <Scale>"},
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "sample.pdf")
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4 sample")

            with patch.dict(
                os.environ,
                {
                    "SENDER_EMAIL": "sender@example.com",
                    "RECEIVER_EMAIL": "recv@example.com",
                    "GMAIL_APP_PASSWORD": "abcd efgh ijkl mnop",
                },
            ):
                with patch("main.time.sleep"):
                    with patch("main.smtplib.SMTP_SSL") as mock_smtp:
                        mock_server = MagicMock()
                        mock_smtp.return_value.__enter__.return_value = mock_server
                        mock_server.sendmail.side_effect = [OSError("Transient timeout"), None]

                        main.dispatch_via_email(digest, pdf_path=pdf_path)
                        self.assertEqual(mock_server.sendmail.call_count, 2)
                        import email as email_pkg
                        parsed_msg = email_pkg.message_from_string(mock_server.sendmail.call_args.args[2])
                        html_parts = [
                            part.get_payload(decode=True).decode("utf-8")
                            for part in parsed_msg.walk()
                            if part.get_content_type() == "text/html"
                        ]
                        self.assertEqual(len(html_parts), 1)
                        self.assertNotIn("<script>", html_parts[0])
                        self.assertIn("&lt;script&gt;", html_parts[0])
                        self.assertIn("Date", parsed_msg)

    def test_same_day_idempotency_skips_duplicate_run(self):
        today_ist = main.get_local_now().strftime("%Y-%m-%d")
        with patch("main.load_history", return_value={"last_delivered_date": today_ist, "delivered_topics": []}):
            with patch("main.fetch_raw_signals") as mock_fetch:
                main.main([])
                mock_fetch.assert_not_called()


class TestWorkflowAndN8NArtifacts(unittest.TestCase):
    def test_n8n_workflow_graph_and_expressions(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        n8n_path = os.path.join(root, "daily_tech_pulse_n8n.json")
        with open(n8n_path, "r", encoding="utf-8") as f:
            wf = json.load(f)

        self.assertEqual(wf.get("settings", {}).get("timezone"), "Asia/Kolkata")
        node_names = {n["name"] for n in wf["nodes"]}
        self.assertIn("Wait & Merge All Sources", node_names)
        self.assertIn("Fetch OpenRouter New Models", node_names)
        self.assertIn("Fetch Tech Giant AI News", node_names)

        groq_node = next(n for n in wf["nodes"] if n["name"] == "Groq AI & System Design Curation")
        self.assertTrue(groq_node["parameters"]["jsonBody"].startswith("={{ JSON.stringify("))

        for src, conn_obj in wf["connections"].items():
            self.assertIn(src, node_names)
            for branch in conn_obj.get("main", []):
                for edge in branch:
                    self.assertIn(edge["node"], node_names)

    def test_github_workflow_has_no_unreliable_schedule_cron(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        yml_path = os.path.join(root, ".github", "workflows", "daily_briefing.yml")
        with open(yml_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertNotIn("\n  schedule:\n", content)
        self.assertIn("concurrency:", content)
        self.assertIn("actions/checkout@v7", content)


if __name__ == "__main__":
    unittest.main()
