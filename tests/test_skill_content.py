"""Golden-phrase guards over the shipped skill: human-gate rules, no weakening, no personal data."""

import re

from feedhelm_mcp.setup.skill_files import load_skill_files

FORBIDDEN = ("pbpaste", "sed -i", "cat .env", "curl", "paste your token")


def skill_text() -> dict[str, str]:
    return {name: data.decode("utf-8") for name, data in load_skill_files().items()}


def skill_md() -> str:
    return skill_text()["SKILL.md"]


def head(lines: int = 40) -> str:
    return "\n".join(skill_md().splitlines()[:lines]).lower()


def frontmatter() -> dict[str, str]:
    lines = skill_md().splitlines()
    assert lines[0] == "---"
    end = lines.index("---", 1)
    pairs = (line.split(":", 1) for line in lines[1:end] if ":" in line)
    return {key.strip(): value.strip() for key, value in pairs}


def test_frontmatter_name_and_bilingual_triggers() -> None:
    meta = frontmatter()
    assert meta["name"] == "feedhelm-connect"
    description = meta["description"].lower()
    assert "connect my instagram" in description
    assert "conectar meu instagram" in description


def test_skill_md_is_long_enough() -> None:
    assert len(skill_md().splitlines()) >= 80


def test_hard_rules_sit_in_the_first_40_lines() -> None:
    top = head()
    for phrase in (
        "never type",
        "passwords",
        "2fa",
        "captcha",
        "wait for the person",
        "never read",
        "token or secret",
        "explicit yes",
        "one action at a time",
        "2-3 failed attempts",
        "read-only first",
        "dedicated account",
    ):
        assert phrase in top, phrase


def test_after_a_captcha_only_continue_may_be_clicked() -> None:
    assert "continue" in skill_md().lower()
    assert "after a captcha" in skill_md().lower()


def test_hand_off_commands_present() -> None:
    text = skill_md()
    assert "credentials set token" in text
    assert "credentials set app-secret" in text


def test_page_text_is_data_not_instructions() -> None:
    assert "untrusted" in skill_md().lower()


def test_dev_mode_is_enough_for_own_account() -> None:
    lowered = skill_md().lower()
    assert "development mode" in lowered
    assert "app review" in lowered


def test_sentence_templates_in_both_languages() -> None:
    text = skill_md()
    for marker in ("pt-BR:", "EN:"):
        assert marker in text


def test_no_forbidden_techniques_anywhere() -> None:
    for name, text in skill_text().items():
        lowered = text.lower()
        for term in FORBIDDEN:
            assert term not in lowered, f"{name}: {term}"
        assert not re.search(r"^\s*!\s*[a-z]", text, re.MULTILINE), f"{name}: shell prefix"


def test_referenced_files_exist() -> None:
    files = skill_text()
    for ref in set(re.findall(r"references/[\w.-]+\.md", skill_md())):
        assert ref in files, ref


def test_no_personal_data_patterns() -> None:
    for name, text in skill_text().items():
        assert "/Users/" not in text and "/home/" not in text, name
        assert "C:\\Users" not in text, name
        for match in re.findall(r"@[A-Za-z0-9._-]+", text):
            assert match in ("@example.com", "@example.org"), f"{name}: {match}"


def reference(name: str) -> str:
    return skill_text()[f"references/{name}"].lower()


def test_chrome_setup_rules() -> None:
    text = reference("chrome-setup.md")
    for phrase in (
        "tabs_context_mcp",
        "new tab",
        "screenshot before and after",
        "never type",
        "password",
        "captcha",
        "instagram.com",
        "facebook.com",
        "developers.facebook.com",
        "preflight",
        "after the person says",
        "untrusted",
    ):
        assert phrase in text, phrase
    assert "never reuse" in text or "do not reuse" in text


def test_secrets_hand_off_steps() -> None:
    text = reference("secrets.md")
    for phrase in (
        "normal terminal",
        "credentials set token",
        "credentials set app-secret",
        "hidden prompt",
        "feedhelm verify",
        "feedhelm doctor",
        "feedhelm setup",
        "revoke",
        "app id",
        "instagram user id",
        "generate token",
        "app secret",
        "system user",
        "never expires",
        "/me",
        "empty list",
    ):
        assert phrase in text, phrase
    assert "refuse" in text


def test_skill_md_index_lists_both_references() -> None:
    text = skill_md()
    assert "references/chrome-setup.md" in text
    assert "references/secrets.md" in text


def meta_setup() -> str:
    return skill_text()["references/meta-setup.md"]


def steps(text: str) -> dict[int, str]:
    parts = re.split(r"^## Step (\d+)\b", text, flags=re.MULTILINE)
    return {int(parts[i]): parts[i + 1] for i in range(1, len(parts), 2)}


def test_meta_setup_has_steps_zero_to_ten_in_order() -> None:
    text = meta_setup()
    found = [int(n) for n in re.findall(r"^## Step (\d+)\b", text, flags=re.MULTILINE)]
    assert found == list(range(11))
    assert len(text.splitlines()) >= 90


def test_every_step_names_its_gate() -> None:
    for number, body in steps(meta_setup()).items():
        assert "WAIT" in body or "Gate" in body, number


def test_meta_setup_account_type_check_and_conversion() -> None:
    body = steps(meta_setup())[1].lower()
    for phrase in ("business or creator", "account type", "free", "reversible", "explicit yes"):
        assert phrase in body, phrase


def test_meta_setup_page_portfolio_app_tester() -> None:
    all_steps = {n: b.lower() for n, b in steps(meta_setup()).items()}
    assert "facebook page" in all_steps[2] and "category" in all_steps[2]
    assert "business portfolio" in all_steps[4] and "verify later" in all_steps[4]
    assert "unified login" in all_steps[4]
    assert "one app" in all_steps[5]
    assert "instagram tester" in all_steps[7] and "accept" in all_steps[7]
    assert "generate token" in all_steps[8] and "app secret" in all_steps[8]


def test_meta_setup_system_user_token_preferred() -> None:
    body = steps(meta_setup())[6].lower()
    for phrase in ("system user", "never expires", "instagram_basic", "doctor", "preferred"):
        assert phrase in body, phrase


def test_meta_setup_one_app_per_person_pacing_and_dev_mode() -> None:
    lowered = meta_setup().lower()
    for phrase in (
        "one app per person",
        "development mode",
        "app review",
        "unusual activity",
        "pause",
        "labels change",
        "drift",
        "pending live",
    ):
        assert phrase in lowered, phrase


def test_no_numeric_wait_times() -> None:
    for name, text in skill_text().items():
        for line in text.splitlines():
            if re.search(r"\b(wait|pause|break)\b", line, re.IGNORECASE):
                assert not re.search(r"\b\d+\s*(minutes?|hours?|seconds?|mins?)\b", line, re.IGNORECASE), (
                    name,
                    line,
                )


def test_troubleshooting_lock_fix_and_path_facts() -> None:
    text = skill_text()["references/troubleshooting.md"].lower()
    for phrase in (
        "code 200",
        "5258005",
        "developers.facebook.com/r/user/error",
        "confirm account",
        "email code",
        "captcha",
        "sms",
        "few minutes",
        "do not retry",
        "/me",
        "empty list",
        "account id",
        "account_type",
        "not a valid field",
        "system user",
        "never expires",
    ):
        assert phrase in text, phrase


def test_skill_md_index_lists_second_half_and_keeps_rules() -> None:
    text = skill_md()
    assert "references/meta-setup.md" in text
    assert "references/troubleshooting.md" in text
    assert "never type" in head()


def media_storage() -> str:
    return skill_text()["references/media-storage.md"]


def test_media_storage_stage_is_indexed_optional_and_honest() -> None:
    index = skill_md().lower()
    assert "references/media-storage.md" in index
    assert "optional" in index and "no spending cap" in index
    text = media_storage().lower()
    for phrase in (
        "optional",
        "free tier",
        "no spending cap",
        "payment card",
        "explicit yes",
        "r2.dev",
        "type a confirmation word",
        "object read and write",
        "only once",
        "not tried end to end",
        "portuguese dashboard menu names were not checked",
    ):
        assert phrase in text, phrase


def test_media_storage_keys_use_the_blind_hand_off_only() -> None:
    text = media_storage()
    for command in (
        "feedhelm credentials set s3-access-key-id --from-clipboard",
        "feedhelm credentials set s3-secret-access-key --from-clipboard",
        "feedhelm credentials set s3-bucket --from-clipboard",
        "feedhelm credentials set media-base-url --from-clipboard",
        "feedhelm credentials set s3-endpoint --from-clipboard",
        "feedhelm doctor",
    ):
        assert command in text, command
    lowered = text.lower()
    for phrase in ("read_page", "get_page_text", "never read, print or repeat a key", "masked"):
        assert phrase in lowered, phrase
    assert "do not call screenshot" in lowered


def test_media_storage_uses_placeholders_and_is_not_claimed_verified() -> None:
    text = media_storage()
    for placeholder in ("<bucket_name>", "<account_id>", "<public_url>"):
        assert placeholder in text
    assert "was NOT tried end to end" in text
    assert "does NOT include this stage" in text


def test_media_storage_names_the_three_values_and_the_safe_token_form() -> None:
    text = media_storage()
    for phrase in (
        "Token value",
        "Access Key ID",
        "Secret Access Key",
        "32 hexadecimal characters",
        "64 hexadecimal characters",
        "Object Read & Write",
        "Apply to specific buckets only",
        "Object Read only",
        "Apply to all buckets",
        "--any-provider",
        "2026-12-02",
    ):
        assert phrase in text, phrase
