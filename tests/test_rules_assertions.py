"""Unit tests for assertion AST rules (TAU001, TAU002, TAU003, TAU007)."""

from __future__ import annotations

import textwrap

import pytest

from pytest_tautology.config import TautologyConfig
from pytest_tautology.core.context import ParsedTestContext, extract_test_contexts
from pytest_tautology.core.protocol import Finding
from pytest_tautology.rules import (
    RULE_METADATA,
    AssertionFreeRule,
    BroadExceptionRule,
    TautologicalAssertionRule,
    VacuousExistenceRule,
    get_builtin_rules,
)


def _single_ctx(source: str, config: TautologyConfig | None = None) -> ParsedTestContext:
    cfg = config if config is not None else TautologyConfig()
    contexts = extract_test_contexts("tests/sample_test.py", cfg, source=textwrap.dedent(source))
    assert len(contexts) == 1
    return contexts[0]


def _check_single(
    rule: AssertionFreeRule | TautologicalAssertionRule | VacuousExistenceRule | BroadExceptionRule,
    source: str,
    config: TautologyConfig | None = None,
) -> list[Finding]:
    ctx = _single_ctx(source, config=config)
    return rule.check(ctx)


# ---------------------------------------------------------------------------
# Registry / protocol metadata
# ---------------------------------------------------------------------------


def test_rules_exported_and_metadata_consistent() -> None:
    rules = get_builtin_rules()
    by_id = {rule.rule_id: rule for rule in rules}
    assert "TAU001" in by_id
    assert "TAU002" in by_id
    assert "TAU003" in by_id
    assert "TAU007" in by_id

    assert by_id["TAU001"].default_severity == "error"
    assert by_id["TAU002"].default_severity == "error"
    assert by_id["TAU003"].default_severity == "warning"
    assert by_id["TAU007"].default_severity == "warning"

    for rule_id in ("TAU001", "TAU002", "TAU003", "TAU007"):
        name, severity, description = RULE_METADATA[rule_id]
        assert name
        assert severity == by_id[rule_id].default_severity
        assert description


# ---------------------------------------------------------------------------
# TAU001: AssertionFreeRule
# ---------------------------------------------------------------------------


class TestAssertionFreeRule:
    rule = AssertionFreeRule()

    @pytest.mark.parametrize(
        "source",
        [
            """
            def test_empty():
                pass
            """,
            """
            def test_docstring_only():
                '''Nothing happens here.'''
            """,
            """
            def test_calls_sut_without_assert():
                result = compute_total(10, 20)
                format_output(result)
            """,
            """
            async def test_async_without_assert():
                await fetch_data()
            """,
            """
            def test_nested_def_assert_does_not_count():
                def inner():
                    assert 1 == 1
                compute()
            """,
            """
            def test_subscript_call_without_assert(callbacks):
                count: int = 0
                count += 1
                callbacks[0]()
            """,
        ],
    )
    def test_true_positives(self, source: str) -> None:
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "TAU001"
        assert finding.severity == "error"
        assert finding.file_path == "tests/sample_test.py"
        assert finding.message
        assert finding.remediation_hint

    def test_class_method_uses_qualname_and_def_line(self) -> None:
        source = """
        class TestBilling:
            def test_no_assert(self):
                run_job()
        """
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        assert findings[0].test_name == "TestBilling.test_no_assert"
        assert findings[0].line == 3

    @pytest.mark.parametrize(
        "source",
        [
            """
            def test_with_assert():
                x = compute()
                assert x == 1
            """,
            """
            import pytest

            def test_with_pytest_raises():
                with pytest.raises(ValueError):
                    parse_int("bad")
            """,
            """
            import pytest

            def test_with_pytest_warns():
                with pytest.warns(UserWarning):
                    emit_warning()
            """,
            """
            import pytest

            def test_with_deprecated_call():
                with pytest.deprecated_call():
                    old_api()
            """,
            """
            import pytest

            def test_with_pytest_fail():
                if not ok():
                    pytest.fail("unexpected")
            """,
            """
            import pytest

            def test_with_pytest_skip():
                pytest.skip("not configured")
            """,
            """
            import pytest

            def test_with_pytest_xfail():
                pytest.xfail("known bug")
            """,
            """
            import pytest as pt

            def test_with_aliased_pytest():
                with pt.raises(KeyError):
                    lookup("missing")
            """,
            """
            from pytest import raises

            def test_with_imported_raises():
                with raises(KeyError):
                    lookup("missing")
            """,
            """
            def test_with_mock_assert():
                mock = make_mock()
                run(mock)
                mock.assert_called_once()
            """,
            """
            def test_with_chained_mock_assert():
                get_mock().assert_called_with(1)
            """,
            """
            class TestUnittestStyle:
                def test_equal(self):
                    self.assertEqual(1 + 1, 2)
            """,
            """
            def test_with_verify_helper():
                inv = build_invoice()
                verify_invoice(inv)
            """,
            """
            def test_with_assert_prefix_helper():
                x = build_item()
                assert_valid(x)
            """,
            """
            def test_with_check_prefix_helper():
                s = build_state()
                check_state(s)
            """,
            """
            def test_with_attribute_helper():
                validator.verify_payload(data)
            """,
            """
            import pytest

            @pytest.mark.skip
            def test_skipped_marker():
                pass
            """,
            """
            import pytest

            @pytest.mark.skip(reason="not ready")
            def test_skipped_marker_with_reason():
                pass
            """,
            """
            import pytest

            @pytest.mark.xfail
            def test_xfail_marker():
                run_broken()
            """,
            """
            import pytest

            @pytest.mark.skip
            class TestSkippedClass:
                def test_inherited_skip(self):
                    pass
            """,
        ],
    )
    def test_false_positive_guards(self, source: str) -> None:
        findings = _check_single(self.rule, source)
        assert findings == []

    def test_configurable_assertion_helper_prefix(self) -> None:
        source = """
        def test_custom_prefix():
            validate_order(order)
        """
        default_findings = _check_single(self.rule, source)
        assert len(default_findings) == 1
        assert default_findings[0].rule_id == "TAU001"

        custom_cfg = TautologyConfig(assertion_helper_prefixes=("validate_",))
        custom_findings = _check_single(self.rule, source, config=custom_cfg)
        assert custom_findings == []


# ---------------------------------------------------------------------------
# TAU002: TautologicalAssertionRule
# ---------------------------------------------------------------------------


class TestTautologicalAssertionRule:
    rule = TautologicalAssertionRule()

    @pytest.mark.parametrize(
        "assertion",
        [
            "assert True",
            "assert 1",
            "assert -1",
            'assert "nonempty"',
            "assert [1]",
            'assert {"a": 1}',
            "assert not False",
            "assert not None",
            "assert not 0",
            "assert not []",
            "assert not {}",
            "assert not (not True)",
            "assert 1 == 1",
            "assert 1 == 1.0",
            "assert 1 != 2",
            "assert 1 < 2",
            "assert 1 <= 2",
            "assert 2 > 1",
            "assert 2 >= 1",
            'assert "a" == "a"',
            'assert "a" < "b"',
            'assert b"a" < b"b"',
            "assert x == x",
            "assert x is x",
            "assert x <= x",
            "assert x >= x",
            "assert obj.attr == obj.attr",
            "assert len(items) >= 0",
            "assert 0 <= len(items)",
            "assert len(items) > -1",
            "assert -1 < len(items)",
            "assert cond or True",
            "assert cond or 1",
            "assert cond or not False",
            "assert cond or (1 == 1)",
            "assert True and 1",
            "assert a == a == b",
            "assert a == b == b",
            "assert 0 <= len(items) >= 0",
            "assert 0 <= len(items) <= 10 == 10",
        ],
    )
    def test_true_positives(self, assertion: str) -> None:
        source = f"""
        def test_tautology(x, a, b, cond, items, obj):
            {assertion}
        """
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "TAU002"
        assert finding.severity == "error"
        assert finding.line == 3
        assert finding.test_name == "test_tautology"
        assert finding.message
        assert finding.remediation_hint

    def test_multiple_tautologies_report_each_line(self) -> None:
        source = """
        def test_multi(x):
            assert True
            assert x == 1
            assert x == x
        """
        findings = _check_single(self.rule, source)
        assert [f.line for f in findings] == [3, 5]

    @pytest.mark.parametrize(
        "assertion",
        [
            "assert False",
            "assert 0",
            "assert not True",
            "assert 1 == 2",
            'assert 1 < "a"',
            "assert x != x",
            "assert x == y",
            "assert len(items) > 0",
            "assert len(items) >= 1",
            "assert 0 < len(items)",
            "assert 1 <= len(items)",
            "assert len(items) == 0",
            "assert 0 <= len(items) <= 10",
            "assert 10 >= len(items) >= 0",
            "assert -1 < len(items) < 10",
            "assert 10 > len(items) > -1",
            "assert a == b",
            "assert a == b == c",
            "assert cond and True",
            "assert cond or other",
            "assert cond or (a == a == b)",
            'assert User(1, "a") == User(1, "a")',
            "assert get_singleton() is get_singleton()",
            "assert parse(raw) == parse(raw)",
            "assert next(it) == next(it)",
            "assert (v := step()) == (v := step())",
        ],
    )
    def test_false_positive_guards(self, assertion: str) -> None:
        source = f"""
        def test_valid(x, y, a, b, c, cond, other, items, raw, it):
            {assertion}
        """
        findings = _check_single(self.rule, source)
        assert findings == []

    @pytest.mark.parametrize(
        "source",
        [
            """
            async def test_await_self_compare():
                assert (await fetch()) == (await fetch())
            """,
            """
            def test_yield_self_compare():
                assert (yield 1) == (yield 1)
            """,
            """
            def test_yield_from_self_compare(gen):
                assert (yield from gen) == (yield from gen)
            """,
        ],
    )
    def test_effectful_self_compare_false_positive_guards(self, source: str) -> None:
        findings = _check_single(self.rule, source)
        assert findings == []


# ---------------------------------------------------------------------------
# TAU003: VacuousExistenceRule
# ---------------------------------------------------------------------------


class TestVacuousExistenceRule:
    rule = VacuousExistenceRule()

    @pytest.mark.parametrize(
        "body",
        [
            "assert result is not None",
            "assert None is not result",
            "assert isinstance(result, dict)",
            'assert hasattr(result, "id")',
            "assert callable(result)",
            "assert result",
            "assert obj.attr",
            'assert result["key"]',
            "assert result is not None\nassert isinstance(result, str)",
            "assert result is not None and isinstance(result, dict)",
        ],
    )
    def test_true_positives(self, body: str) -> None:
        indented_body = textwrap.indent(body, "    ")
        source = f"\ndef test_vacuous(result, obj):\n{indented_body}\n"
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "TAU003"
        assert finding.severity == "warning"
        assert finding.line == 3
        assert finding.test_name == "test_vacuous"
        assert finding.message
        assert finding.remediation_hint

    @pytest.mark.parametrize(
        "source",
        [
            """
            import pytest

            def test_runtime_skip_does_not_suppress_tau003():
                if not has_env():
                    pytest.skip("missing env")
                result = build()
                assert result is not None
            """,
            """
            import pytest

            def test_runtime_xfail_does_not_suppress_tau003():
                if is_flaky():
                    pytest.xfail("known issue")
                result = build()
                assert result is not None
            """,
            """
            from pytest import skip

            def test_imported_skip_does_not_suppress_tau003():
                if not has_env():
                    skip("missing env")
                result = build()
                assert isinstance(result, dict)
            """,
        ],
    )
    def test_runtime_skip_or_xfail_still_flags_vacuous_assertions(self, source: str) -> None:
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        assert findings[0].rule_id == "TAU003"
        assert findings[0].severity == "warning"

    @pytest.mark.parametrize(
        "source",
        [
            """
            import pytest

            @pytest.mark.smoke
            def test_smoke_existence():
                result = build()
                assert result is not None
            """,
            """
            import pytest

            @pytest.mark.smoke
            class TestSmokeSuite:
                def test_method_smoke(self):
                    result = build()
                    assert result is not None
            """,
            """
            def test_boolean_call_not_vacuous(x):
                assert is_valid(x)
            """,
            """
            def test_vacuous_paired_with_value_assert(x):
                assert x is not None
                assert x.id == 1
            """,
            """
            def test_and_with_value_assert(x):
                assert x is not None and x.id == 1
            """,
            """
            def test_is_none_is_substantive(x):
                assert x is None
            """,
            """
            def test_negated_truthiness_not_vacuous(errors):
                assert not errors
            """,
            """
            import pytest

            def test_with_pytest_raises_not_vacuous():
                with pytest.raises(ValueError) as exc:
                    parse("bad")
                assert exc is not None
            """,
            """
            import pytest

            def test_with_pytest_warns_not_vacuous():
                with pytest.warns(UserWarning):
                    res = legacy()
                assert res is not None
            """,
            """
            def test_with_assertion_helper_not_vacuous():
                inv = build()
                verify_invoice(inv)
                assert inv is not None
            """,
            """
            def test_with_mock_assert_not_vacuous(mock):
                res = run(mock)
                mock.assert_called_once()
                assert res is not None
            """,
            """
            def test_zero_assertions_owned_by_tau001():
                run()
            """,
            """
            def test_constant_true_owned_by_tau002():
                assert True
            """,
        ],
    )
    def test_false_positive_guards(self, source: str) -> None:
        findings = _check_single(self.rule, source)
        assert findings == []


# ---------------------------------------------------------------------------
# TAU007: BroadExceptionRule
# ---------------------------------------------------------------------------


class TestBroadExceptionRule:
    rule = BroadExceptionRule()

    @pytest.mark.parametrize(
        "source",
        [
            """
            def test_swallowed_exception():
                try:
                    work()
                except Exception:
                    pass
            """,
            """
            def test_swallowed_base_exception():
                try:
                    work()
                except BaseException:
                    ...
            """,
            """
            def test_swallowed_bare_except():
                try:
                    work()
                except:
                    pass
            """,
            """
            def test_swallowed_tuple_with_exception():
                try:
                    work()
                except (ValueError, Exception):
                    pass
            """,
            """
            import builtins

            def test_swallowed_builtins_exception():
                try:
                    work()
                except builtins.Exception:
                    pass
            """,
            """
            import pytest

            def test_raises_exception_bare():
                with pytest.raises(Exception):
                    work()
            """,
            """
            import pytest

            def test_raises_base_exception():
                with pytest.raises(BaseException):
                    work()
            """,
            """
            import pytest

            def test_raises_tuple_including_exception():
                with pytest.raises((ValueError, Exception)):
                    work()
            """,
            """
            import pytest

            def test_raises_exception_unused_exc_info():
                with pytest.raises(Exception) as exc:
                    work()
            """,
            """
            import pytest

            def test_raises_exception_match_none():
                with pytest.raises(Exception, match=None):
                    work()
            """,
            """
            import pytest

            def test_raises_exception_keyword_arg():
                with pytest.raises(expected_exception=Exception):
                    work()
            """,
            """
            from pytest import raises

            def test_imported_raises_exception():
                with raises(Exception):
                    work()
            """,
            """
            import pytest

            def test_direct_call_raises_exception():
                pytest.raises(Exception, work)
            """,
            """
            import pytest

            def test_assigned_raises_exception_unused():
                exc = pytest.raises(Exception, work)
            """,
            """
            import pytest

            def test_ann_assigned_raises_exception_unused():
                exc: object = pytest.raises(Exception, work)
            """,
            """
            import pytest

            def test_walrus_raises_exception_unused():
                if (exc := pytest.raises(Exception, work)):
                    pass
            """,
        ],
    )
    def test_true_positives(self, source: str) -> None:
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        finding = findings[0]
        assert finding.rule_id == "TAU007"
        assert finding.severity == "warning"
        assert finding.file_path == "tests/sample_test.py"
        assert finding.message
        assert finding.remediation_hint

    def test_overwritten_exc_info_flags_first_uninspected_block(self) -> None:
        source = """
        import pytest

        def test_reused_exc_name():
            with pytest.raises(Exception) as exc:
                work_first()
            with pytest.raises(Exception) as exc:
                work_second()
            assert "boom" in str(exc.value)
        """
        findings = _check_single(self.rule, source)
        assert len(findings) == 1
        assert findings[0].line == 5

    @pytest.mark.parametrize(
        "source",
        [
            """
            import pytest

            def test_raises_value_error():
                with pytest.raises(ValueError):
                    work()
            """,
            """
            import pytest

            def test_raises_dynamic_error_class():
                with pytest.raises(get_error_cls()):
                    work()
            """,
            """
            import pytest

            def test_raises_custom_error():
                with pytest.raises(CustomError):
                    work()
            """,
            """
            import pytest

            def test_raises_specific_tuple():
                with pytest.raises((ValueError, TypeError)):
                    work()
            """,
            """
            import pytest

            def test_raises_exception_with_match():
                with pytest.raises(Exception, match="boom"):
                    work()
            """,
            """
            import pytest

            def test_raises_exception_with_exc_assert():
                with pytest.raises(Exception) as exc:
                    work()
                assert "boom" in str(exc.value)
            """,
            """
            import pytest

            def test_raises_exception_with_exc_match_method():
                with pytest.raises(Exception) as exc:
                    work()
                exc.match("boom")
            """,
            """
            import pytest

            def test_raises_exception_rebound_from_value():
                with pytest.raises(Exception) as exc:
                    work()
                exc = exc.value
                assert "boom" in str(exc)
            """,
            """
            import pytest

            def test_assigned_raises_exception_inspected():
                exc = pytest.raises(Exception, work)
                assert "boom" in str(exc.value)
            """,
            """
            def test_try_except_with_assert():
                try:
                    work()
                except Exception as e:
                    assert "bad" in str(e)
            """,
            """
            import pytest

            def test_try_except_with_pytest_fail():
                try:
                    work()
                except Exception:
                    pytest.fail("unexpected failure")
            """,
            """
            def test_try_except_with_reraise():
                try:
                    work()
                except Exception:
                    raise
            """,
            """
            def test_try_except_with_helper_call():
                try:
                    work()
                except Exception as e:
                    verify_error(e)
            """,
            """
            def test_try_except_specific_exception():
                try:
                    work()
                except ValueError:
                    pass
            """,
        ],
    )
    def test_false_positive_guards(self, source: str) -> None:
        findings = _check_single(self.rule, source)
        assert findings == []
