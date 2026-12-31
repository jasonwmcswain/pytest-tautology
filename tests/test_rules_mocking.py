"""Unit tests for mocking and complexity AST rules (TAU004, TAU005, TAU006, TAU008)."""

from __future__ import annotations

import textwrap

import pytest

from pytest_tautology.config import TautologyConfig
from pytest_tautology.core.context import ParsedTestContext, extract_test_contexts
from pytest_tautology.core.protocol import Finding
from pytest_tautology.rules import (
    RULE_METADATA,
    MirroredLogicRule,
    MockEchoRule,
    PatchExplosionRule,
    SutSelfMockingRule,
    get_builtin_rules,
)


def _single_ctx(source: str, config: TautologyConfig | None = None) -> ParsedTestContext:
    cfg = config if config is not None else TautologyConfig()
    contexts = extract_test_contexts("tests/sample_test.py", cfg, source=textwrap.dedent(source))
    assert len(contexts) == 1
    return contexts[0]


def _check_single(
    rule: MockEchoRule | PatchExplosionRule | SutSelfMockingRule | MirroredLogicRule,
    source: str,
    config: TautologyConfig | None = None,
) -> list[Finding]:
    ctx = _single_ctx(source, config=config)
    return rule.check(ctx)


# ---------------------------------------------------------------------------
# Full built-in registry & metadata consistency (TAU001..TAU008)
# ---------------------------------------------------------------------------


def test_builtin_registry_has_all_eight_rules_in_canonical_order() -> None:
    rules = get_builtin_rules()
    expected_ids = [f"TAU00{i}" for i in range(1, 9)]
    assert [rule.rule_id for rule in rules] == expected_ids

    by_id = {rule.rule_id: rule for rule in rules}
    assert by_id["TAU004"].default_severity == "error"
    assert by_id["TAU005"].default_severity == "warning"
    assert by_id["TAU006"].default_severity == "error"
    assert by_id["TAU008"].default_severity == "info"

    assert list(RULE_METADATA.keys()) == expected_ids
    for rule_id in expected_ids:
        name, severity, description = RULE_METADATA[rule_id]
        assert name
        assert severity == by_id[rule_id].default_severity
        assert description


# ---------------------------------------------------------------------------
# TAU004: MockEchoRule
# ---------------------------------------------------------------------------


class TestMockEchoRule:
    rule = MockEchoRule()

    @pytest.mark.parametrize(
        "source",
        [
            """
            from unittest.mock import Mock

            def test_mock_return_value_via_var():
                m = Mock(return_value=100)
                res = m()
                assert res == 100
            """,
            """
            from unittest.mock import MagicMock

            def test_magic_mock_return_value_attr():
                m = MagicMock()
                m.return_value = "ok"
                assert m() == "ok"
            """,
            """
            from unittest.mock import patch

            def test_with_patch_return_value():
                with patch("pkg.calc", return_value=42) as m:
                    assert m() == 42
            """,
            """
            def test_mocker_patch_direct_symbol_call(mocker):
                mocker.patch("pkg.fetch", return_value={"a": 1})
                res = fetch()
                assert res == {"a": 1}
            """,
            """
            from unittest.mock import Mock

            def test_mock_return_value_shared_expected_var():
                expected = {"id": 1}
                m = Mock(return_value=expected)
                res = m()
                assert res == expected
            """,
            """
            def test_monkeypatch_lambda_return_value(monkeypatch):
                monkeypatch.setattr(mod, "fetch", lambda: 99)
                res = mod.fetch()
                assert res == 99
            """,
            """
            from unittest.mock import Mock

            def test_direct_mock_echo_flagged_even_with_extra_assertions():
                m = Mock(return_value=1)
                res = m()
                assert res == 1
                assert service.calls == 1
            """,
            """
            from unittest.mock import AsyncMock

            async def test_async_mock_echo():
                m = AsyncMock(return_value=42)
                res = await m()
                assert res == 42
            """,
            """
            from unittest.mock import patch

            @patch("pkg.calc", return_value=42)
            def test_decorator_patch_bound_mock(mock_calc):
                assert mock_calc() == 42
            """,
            """
            from unittest.mock import patch

            @patch("pkg.calc", return_value=42)
            def test_decorator_patch_direct_symbol(mock_calc):
                res = calc()
                assert 42 == res
            """,
            """
            def test_mocker_bound_return_value_assigned_later(mocker):
                m = mocker.patch("pkg.fetch")
                m.return_value = {"a": 1}
                res = fetch()
                assert res == {"a": 1}
            """,
            """
            from unittest.mock import patch

            def test_result_captured_inside_with_asserted_outside():
                with patch("pkg.calc", return_value=42) as m:
                    res = m()
                assert res == 42
            """,
            """
            from unittest.mock import Mock

            def test_mock_echo_is_identity():
                sentinel = object()
                m = Mock(return_value=sentinel)
                assert m() is sentinel
            """,
            """
            from unittest.mock import Mock

            def test_mock_echo_none_return_value():
                m = Mock(return_value=None)
                assert m() is None
            """,
            """
            from unittest.mock import Mock

            def test_monkeypatch_mock_variable(monkeypatch):
                fake = Mock(return_value=99)
                monkeypatch.setattr(mod, "fetch", fake)
                assert mod.fetch() == 99
            """,
            """
            from unittest.mock import MagicMock

            def test_subattribute_return_value():
                client = MagicMock()
                client.fetch.return_value = 7
                assert client.fetch() == 7
            """,
            """
            from unittest.mock import Mock

            def test_expected_variable_resolved_against_literal():
                expected = {"id": 1}
                m = Mock(return_value=expected)
                res = m()
                assert res == {"id": 1}
            """,
            """
            import unittest.mock as um

            def test_aliased_mock_module():
                m = um.Mock(return_value="done")
                assert m() == "done"
            """,
            """
            from unittest.mock import Mock

            def test_compound_and_assert_with_mock_echo():
                m = Mock(return_value=100)
                assert m() == 100 and m.called
            """,
            """
            from unittest.mock import Mock

            def test_mock_variable_alias():
                m = Mock(return_value=100)
                alias = m
                assert alias() == 100
            """,
            """
            from unittest.mock import Mock

            def test_annotated_mock_assignment():
                m: Mock = Mock(return_value=100)
                res: int = m()
                assert res == 100
            """,
            """
            from unittest.mock import Mock

            def test_monkeypatch_two_arg_string_with_mock_var(monkeypatch):
                fake = Mock(return_value=99)
                monkeypatch.setattr("pkg.fetch", fake)
                assert fetch() == 99
            """,
            """
            from unittest.mock import Mock, patch

            def test_patch_with_new_kwarg_mock_var():
                fake = Mock(return_value=77)
                with patch("pkg.fetch", new=fake):
                    assert fetch() == 77
            """,
            """
            from unittest.mock import Mock, patch

            def test_patch_object_with_positional_new_mock_var():
                fake = Mock(return_value=88)
                with patch.object(mod, "fetch", fake):
                    assert mod.fetch() == 88
            """,
            """
            from unittest.mock import Mock

            def test_mock_echo_inside_control_flow_and_walrus():
                if (m := Mock(return_value=5)):
                    try:
                        assert m() == 5
                    except AssertionError:
                        raise
            """,
            """
            from unittest.mock import patch

            def test_nested_with_patch_restores_outer_return_value():
                with patch("pkg.calc", return_value=1):
                    with patch("pkg.calc", return_value=2):
                        pass
                    assert calc() == 1
            """,
            """
            from unittest.mock import Mock

            def test_literal_return_value_compared_to_expected_var():
                expected = 100
                m = Mock(return_value=100)
                assert m() == expected
            """,
        ],
    )
    def test_true_positives(self, source: str) -> None:
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "TAU004"
        assert finding.severity == "error"
        assert finding.file_path == "tests/sample_test.py"
        assert finding.message
        assert finding.remediation_hint

    def test_class_method_uses_qualname_and_assert_line(self) -> None:
        source = """
        from unittest.mock import Mock

        class TestPayments:
            def test_charge(self):
                m = Mock(return_value=50)
                res = m()
                assert res == 50
        """
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        assert findings[0].test_name == "TestPayments.test_charge"
        assert findings[0].line == 8

    @pytest.mark.parametrize(
        "source",
        [
            """
            from unittest.mock import Mock

            def test_transformed_mock_result():
                m = Mock(return_value=10)
                res = add_five(m())
                assert res == 15
            """,
            """
            from unittest.mock import Mock

            def test_mock_passed_into_sut():
                m = Mock(return_value=100)
                res = compute(m)
                assert res == 200
            """,
            """
            def test_sut_uses_patched_dependency(mocker):
                mocker.patch("pkg.db.get_user", return_value={"name": "Ada"})
                res = format_user(1)
                assert res == "Ada"
            """,
            """
            from unittest.mock import Mock

            def test_sut_returns_scalar_with_mock_call_verification():
                db = Mock(return_value=1)
                service = Service(db)
                res = service.run()
                assert res == 1
                db.assert_called_once_with("query")
            """,
            """
            from unittest.mock import Mock

            def test_reassigned_result_is_not_mock_echo():
                m = Mock(return_value=100)
                res = m()
                res = normalize(res)
                assert res == 100
            """,
            """
            from unittest.mock import Mock

            def test_augmented_result_is_not_mock_echo():
                m = Mock(return_value=100)
                res = m()
                res += 0
                assert res == 100
            """,
            """
            from unittest.mock import Mock

            def test_tuple_rebind_invalidates_mock_result():
                m = Mock(return_value=100)
                res = m()
                res, other = fetch_pair()
                assert res == 100
            """,
            """
            from unittest.mock import Mock

            def test_rebound_expected_variable_not_echo():
                x = 100
                m = Mock(return_value=x)
                res = m()
                x = 200
                assert res == x
            """,
            """
            from unittest.mock import Mock

            def test_different_expected_value():
                m = Mock(return_value=100)
                assert m() == 200
            """,
            """
            from unittest.mock import Mock

            def test_not_equal_operator():
                m = Mock(return_value=100)
                assert m() != 100
            """,
            """
            from unittest.mock import Mock

            def test_unconfigured_mock():
                m = Mock()
                assert m() == 100
            """,
            """
            from unittest.mock import Mock

            def test_unconfigured_attribute_on_mock():
                m = Mock(return_value=100)
                assert m.other() == 100
            """,
            """
            from unittest.mock import patch

            def test_symbol_called_after_with_patch_exits():
                with patch("pkg.calc", return_value=42):
                    pass
                assert calc() == 42
            """,
            """
            from unittest.mock import patch

            def test_with_patch_return_value_assigned_in_body_does_not_leak_after_exit():
                with patch("pkg.calc") as m:
                    m.return_value = 42
                assert calc() == 42
            """,
            """
            from unittest.mock import patch

            def test_inner_unconfigured_with_patch_clears_outer_return_value():
                with patch("pkg.calc", return_value=1):
                    with patch("pkg.calc"):
                        assert calc() == 1
            """,
            """
            from my_app.service import run

            def test_explicit_import_sut_sharing_leaf_name_with_patched_collaborator(mocker):
                mocker.patch("my_app.worker.run", return_value=42)
                assert run() == 42
            """,
            """
            def test_monkeypatch_different_module_attr(monkeypatch):
                monkeypatch.setattr(mod, "fetch", lambda: 99)
                res = other.fetch()
                assert res == 99
            """,
            """
            from unittest.mock import MagicMock

            def test_overwritten_return_value_does_not_match_old():
                m = MagicMock(return_value=100)
                m.return_value = 200
                assert m() == 100
            """,
            """
            from unittest.mock import Mock

            def test_for_loop_and_with_rebind_mock_result():
                m = Mock(return_value=100)
                res = m()
                for res in compute_items():
                    with open("dummy") as res:
                        assert res == 100
            """,
        ],
    )
    def test_false_positive_guards(self, source: str) -> None:
        assert _check_single(self.rule, source) == []

    def test_inner_unconfigured_with_patch_restores_outer_return_value_on_exit(self) -> None:
        source = """
        from unittest.mock import patch

        def test_outer_restored_after_unconfigured_inner():
            with patch("pkg.calc", return_value=1):
                with patch("pkg.calc"):
                    assert calc() == 1
                assert calc() == 1
        """
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        assert findings[0].line == 8

    def test_fixture_injected_mock_without_mock_import(self) -> None:
        source = """
        def test_fixture_echo(mock_client):
            mock_client.fetch.return_value = {"ok": True}
            assert mock_client.fetch() == {"ok": True}
        """
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        assert findings[0].rule_id == "TAU004"
        assert findings[0].severity == "error"
        assert findings[0].line == 4


# ---------------------------------------------------------------------------
# TAU005: PatchExplosionRule
# ---------------------------------------------------------------------------


class TestPatchExplosionRule:
    rule = PatchExplosionRule()

    def test_four_combined_patches_flags_with_default_limit(self) -> None:
        source = """
        from unittest.mock import patch

        @patch("pkg.a")
        def test_overmocked(mock_a, mocker, monkeypatch):
            with patch("pkg.b"):
                mocker.patch("pkg.c")
                monkeypatch.setattr(mod, "d", lambda: 1)
                assert run() == 1
        """
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "TAU005"
        assert finding.severity == "warning"
        assert finding.test_name == "test_overmocked"
        assert finding.line == 5
        assert "4" in finding.message
        assert "3" in finding.message
        assert finding.remediation_hint

    def test_class_method_uses_qualname_and_custom_max_mocks(self) -> None:
        source = """
        from unittest.mock import patch

        class TestOrders:
            @patch("pkg.a")
            @patch("pkg.b")
            def test_submit(self, mock_b, mock_a):
                assert submit() is True
        """
        findings = _check_single(self.rule, source, config=TautologyConfig(max_mocks=1))
        assert len(findings) == 1
        assert findings[0].test_name == "TestOrders.test_submit"
        assert findings[0].line == 7

    def test_boundary_three_patches_allowed_with_default_max_mocks(self) -> None:
        source = """
        from unittest.mock import patch

        @patch("pkg.a")
        def test_exactly_three(mock_a, mocker, monkeypatch):
            with patch("pkg.b"):
                mocker.patch("pkg.c")
                assert run() == 1
        """
        assert _check_single(self.rule, source) == []

    def test_five_patches_allowed_when_max_mocks_is_five(self) -> None:
        source = """
        from unittest.mock import patch

        @patch("pkg.a")
        @patch("pkg.b")
        def test_five_allowed(mock_b, mock_a, mocker, monkeypatch):
            with patch("pkg.c"):
                mocker.patch("pkg.d")
                monkeypatch.setattr(mod, "e", lambda: 1)
                assert run() == 1
        """
        assert _check_single(self.rule, source, config=TautologyConfig(max_mocks=5)) == []

    def test_zero_patches_allowed(self) -> None:
        source = """
        def test_no_patches():
            assert 1 + 1 == 2
        """
        assert _check_single(self.rule, source) == []


# ---------------------------------------------------------------------------
# TAU006: SutSelfMockingRule
# ---------------------------------------------------------------------------


class TestSutSelfMockingRule:
    rule = SutSelfMockingRule()

    @pytest.mark.parametrize(
        "source",
        [
            """
            from unittest.mock import patch

            @patch("billing.tax.calculate_tax")
            def test_calculate_tax(mock_calc):
                mock_calc.return_value = 10
                assert mock_calc() == 10
            """,
            """
            from unittest.mock import patch

            def test_calculate_tax():
                with patch.object(Engine, "calculate_tax", return_value=10):
                    assert Engine().calculate_tax() == 10
            """,
            """
            def test_calculate_tax(mocker):
                mocker.patch("app.calculate_tax", return_value=10)
                assert calculate_tax() == 10
            """,
            """
            def test_calculate_tax(monkeypatch):
                monkeypatch.setattr(tax, "calculate_tax", fake)
                assert tax.calculate_tax() == 10
            """,
            """
            def test_calculate_tax(monkeypatch):
                monkeypatch.setattr("billing.tax.calculate_tax", fake)
                assert calculate_tax() == 10
            """,
        ],
    )
    def test_true_positives(self, source: str) -> None:
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "TAU006"
        assert finding.severity == "error"
        assert finding.test_name == "test_calculate_tax"
        assert "calculate_tax" in finding.message
        assert finding.remediation_hint

    def test_class_method_extracts_method_subject_and_reports_qualname(self) -> None:
        source = """
        from unittest.mock import patch

        class TestBilling:
            def test_calculate_tax(self):
                with patch("billing.tax.calculate_tax", return_value=5):
                    assert calculate_tax() == 5
        """
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        assert findings[0].test_name == "TestBilling.test_calculate_tax"
        assert findings[0].line == 6

    @pytest.mark.parametrize(
        "source",
        [
            """
            from unittest.mock import patch

            @patch("billing.db.fetch_rate")
            def test_calculate_tax(mock_rate):
                mock_rate.return_value = 0.1
                assert calculate_tax(100) == 10
            """,
            """
            from unittest.mock import patch

            @patch("mail.send_email")
            def test_create_user_sends_email(mock_send):
                create_user("ada@example.com")
                mock_send.assert_called_once()
            """,
            """
            def test_calculate_tax(mocker):
                spy = mocker.spy(billing, "calculate_tax")
                assert billing.calculate_tax(100) == 10
                spy.assert_called_once()
            """,
            """
            def test_calculate_tax(monkeypatch):
                monkeypatch.setitem(config, "calculate_tax", True)
                assert calculate_tax(100) == 10
            """,
            """
            from unittest.mock import patch

            def test_calculate_tax():
                with patch.dict(os.environ, {"calculate_tax": "1"}):
                    assert calculate_tax(100) == 10
            """,
            """
            from unittest.mock import DEFAULT, patch

            def test_billing():
                with patch.multiple("app.billing", helper=DEFAULT):
                    assert billing(100) == 10
            """,
            """
            from unittest.mock import DEFAULT

            def test_billing(mocker):
                mocker.patch.multiple("app.billing", helper=DEFAULT)
                assert billing(100) == 10
            """,
            """
            from unittest.mock import patch

            @patch("pkg.something")
            def test_(mock_something):
                assert something() == 1
            """,
        ],
    )
    def test_false_positive_guards(self, source: str) -> None:
        assert _check_single(self.rule, source) == []


# ---------------------------------------------------------------------------
# TAU008: MirroredLogicRule
# ---------------------------------------------------------------------------


class TestMirroredLogicRule:
    rule = MirroredLogicRule()

    @pytest.mark.parametrize(
        "source",
        [
            """
            def test_nested_for_if_elif_else():
                total = 0
                for group in groups:
                    for item in group:
                        if item > 10:
                            total += item * 2
                        elif item > 0:
                            total += item
                        else:
                            total -= 1
                assert compute(groups) == total
            """,
            """
            def test_inner_helper_mirrors_branches():
                def expected_tax(amount, region):
                    if region == "US":
                        if amount > 100:
                            return amount * 0.1
                        return amount * 0.05
                    elif region == "EU":
                        return amount * 0.2
                    elif region == "UK":
                        return amount * 0.15
                    return 0

                assert calc_tax(150, "US") == expected_tax(150, "US")
            """,
            """
            def test_boolean_conditions_in_if():
                expected = 0
                if a and b and c and d:
                    expected = 1
                assert run(a, b, c, d) == expected
            """,
            """
            def test_while_try_ifexp_match():
                i = 0
                while i < 3:
                    try:
                        val = 1 if i > 0 else 0
                    except ValueError:
                        val = -1
                    match val:
                        case 1 if i > 0 and i < 10:
                            i += 1
                        case _:
                            i += 2
                assert i >= 3
            """,
            """
            def test_if_condition_containing_ifexp():
                if (a if b and c else d) and e:
                    res = 1
                else:
                    res = 2
                assert compute() == res
            """,
            """
            def test_match_with_guarded_wildcard_counts_as_branch(val, flag):
                match val:
                    case 1:
                        out = "one"
                    case 2:
                        out = "two"
                    case 3:
                        out = "three"
                    case _ if flag:
                        out = "guarded"
                assert render(val, flag) == out
            """,
            """
            def test_decorated_first_body_statement_not_skipped(a, b, c, d, e, f):
                @deco(a if b and c and d and e else f)
                def stub():
                    return 1

                assert stub() == 1
            """,
        ],
    )
    def test_true_positives(self, source: str) -> None:
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "TAU008"
        assert finding.severity == "info"
        assert finding.file_path == "tests/sample_test.py"
        assert finding.message
        assert finding.remediation_hint

    def test_class_method_uses_qualname_and_def_line(self) -> None:
        source = """
        class TestPricing:
            def test_complex_oracle(self):
                total = 0
                for x in items:
                    if x > 10:
                        total += 2
                    elif x > 5:
                        total += 1
                    elif x > 0:
                        total += 0.5
                assert price(items) == total
        """
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        assert findings[0].test_name == "TestPricing.test_complex_oracle"
        assert findings[0].line == 3

    @pytest.mark.parametrize(
        "source",
        [
            """
            def test_simple_complexity_at_boundary_four():
                total = 0
                for item in items:
                    if item > 10:
                        total += 2
                    elif item > 0:
                        total += 1
                    else:
                        total += 0
                assert compute(items) == total
            """,
            """
            import pytest

            @pytest.mark.parametrize(
                "x,expected",
                [
                    (i, i * 2 if i > 0 and i < 10 else (i if i == 0 else -i))
                    for i in range(-5, 15)
                    if i != 3 and i != 7
                ],
            )
            def test_parametrized_complex_builder(x, expected):
                assert transform(x) == expected
            """,
            """
            def test_comprehensions_and_generators_excluded():
                doubled = [x * 2 for x in items if x > 0 and x < 100]
                mapped = {k: v for k, v in pairs if k is not None and v > 0}
                unique = {x for x in items if x % 2 == 0 or x % 3 == 0}
                total = sum(x if x > 0 else 0 for x in items if x != 5)
                assert process(items) == (doubled, mapped, unique, total)
            """,
            """
            import pytest

            def test_multiple_with_statements(tmp_path):
                with open(tmp_path / "a.txt", "w") as f1:
                    f1.write("a")
                with open(tmp_path / "b.txt", "w") as f2:
                    f2.write("b")
                with open(tmp_path / "c.txt", "w") as f3:
                    f3.write("c")
                with open(tmp_path / "d.txt", "w") as f4:
                    f4.write("d")
                with pytest.raises(ValueError):
                    parse_invalid()
            """,
            """
            def test_boolean_assert_not_control_flow():
                res = fetch()
                assert res.ok and res.code == 200 and res.body and res.headers and res.elapsed >= 0
            """,
            """
            def test_branchless_fake_transport_class():
                class FakeTransport:
                    def connect(self):
                        return True

                    def send(self, payload):
                        return len(payload)

                    async def recv(self):
                        return b"ok"

                    def close(self):
                        return None

                transport = FakeTransport()
                assert transport.send(b"hi") == 2
            """,
            """
            def test_four_straight_line_click_command_stubs():
                @click.command()
                def cmd_init():
                    return "init"

                @click.command()
                def cmd_build():
                    return "build"

                @click.command()
                def cmd_test():
                    return "test"

                @click.command()
                def cmd_deploy():
                    return "deploy"

                assert [cmd_init(), cmd_build(), cmd_test(), cmd_deploy()] == [
                    "init",
                    "build",
                    "test",
                    "deploy",
                ]
            """,
            """
            def test_match_with_unguarded_wildcard_does_not_increment_complexity(val):
                match val:
                    case 1:
                        out = "one"
                    case 2:
                        out = "two"
                    case 3:
                        out = "three"
                    case _:
                        out = "other"
                assert render(val) == out
            """,
        ],
    )
    def test_false_positive_guards(self, source: str) -> None:
        assert _check_single(self.rule, source) == []
