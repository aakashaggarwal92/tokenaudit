"""A concrete application test, plus tests for the measurement helpers."""

import unittest

from retry_lab import early_gaps, fixture, violations


def ask_once(base_url, sdk_retries):
    """Example application code. Replace this function with your own adapter."""
    import httpx2
    import openai
    from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_fixed

    with openai.OpenAI(
        api_key="local",
        base_url=base_url + "/v1",
        max_retries=sdk_retries,
        http_client=httpx2.Client(trust_env=False),
        timeout=5,
    ) as client:

        @retry(
            retry=retry_if_exception_type(openai.InternalServerError),
            stop=stop_after_attempt(3),
            wait=wait_fixed(0.2),
            reraise=True,
        )
        def run():
            response = client.chat.completions.create(
                model="local-fixture", messages=[{"role": "user", "content": "ping"}]
            )
            return response.choices[0].message.content

        return run()


class ApplicationTests(unittest.TestCase):
    def test_stacked_reproduction(self):
        import openai

        with fixture("openai", [503]) as (url, events, _):
            with self.assertRaises(openai.InternalServerError):
                ask_once(url, sdk_retries=2)
            self.assertEqual([e["status"] for e in events], [503] * 9)

    def test_one_retry_owner_respects_budget(self):
        import openai

        with fixture("openai", [503]) as (url, events, _):
            with self.assertRaises(openai.InternalServerError):
                ask_once(url, sdk_retries=0)
            self.assertEqual(len(events), 3)

    def test_recovers(self):
        with fixture("openai", [503, 200]) as (url, events, _):
            self.assertEqual(ask_once(url, sdk_retries=0), "ok")
            self.assertEqual(len(events), 2)

    def test_bad_input_is_terminal(self):
        import openai

        with fixture("openai", [400]) as (url, events, _):
            with self.assertRaises(openai.BadRequestError):
                ask_once(url, sdk_retries=2)
            self.assertEqual(len(events), 1)


class MeasurementTests(unittest.TestCase):
    def test_gap_tolerance(self):
        a = {"ms": 100, "retry_after_ms": 1000}
        self.assertEqual(early_gaps([a, {"ms": 1069}]), [1])
        self.assertEqual(early_gaps([a, {"ms": 1070}]), [])

    def test_budget(self):
        row = {"requests": 4, "early_after": [3], "case": "outage"}
        self.assertEqual(violations(row, 3, True), ["request budget", "early retry"])
        self.assertEqual(violations(row, 4, False), [])

    def test_invalid_fixture(self):
        with self.assertRaises(ValueError), fixture("openai", []):
            self.fail("an empty script should fail")


if __name__ == "__main__":
    unittest.main()
