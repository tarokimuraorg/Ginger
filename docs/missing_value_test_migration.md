# MissingValueError 移行時の検証記録

基準は `4cf3a9f`。初回に未分類だった35メソッドについて、A は旧仕様への依存、B は処理系の不具合を示す。該当する C（仕様変更と無関係な回帰）はなかった。

| テスト | 分類 | 原因 |
|---|---|---|
| `test_fatal_cleanup_preserves_original_error_and_prior_pending` | A | fatal cleanup に先立つ print の引数で停止する。独立した div なら元の cleanup を検証できる。 |
| `test_missing_read_trace_includes_missing_value_route` | A | 失敗した初期化が停止するので2回目の読み取り記録は存在しない。 |
| `test_cli_diagnostics_and_exit_codes` | A | 旧 resolve と print 引数の欠如を正常終了とする CLI 期待。独立した div なら終了コード0。 |
| `test_function_violation_keeps_event_and_stopped_environment` | B | 関数の引数評価が MissingValueError で停止すると、既に起きたイベントの関数境界契約を検証しなかった。 |
| `test_resolved_parameter_still_has_no_value` | A | 失敗した実引数は仮引数を生成できず、識別子に対象 failure 契約もない。 |
| `test_resolved_snapshot_does_not_restore_value` | A | 失敗した実引数を渡して Thunk に capture する経路が成立しない。 |
| `test_read_and_read_modify_write_propagate_without_new_event` | A | 再代入が停止し、後続の read-modify-write に到達しない。 |
| `test_failed_initializer_and_assignment_store_failure_state` | A | 失敗した local の初期化は binding を作らず、再代入は以前の値を保持する。 |
| `test_resolved_failure_remains_static_and_runtime_ids_are_preserved` | A | calculate 内の return が先に値を消費する。generic の回復は add を直接保護して検証できる。 |
| `test_failed_initialization_and_assignment_do_not_store_result` | A | 失敗した初期化・再代入で UninitializedBinding を公開する期待。 |
| `test_widening_is_pure_but_propagates_argument_failure` | A | 関数の実引数で停止するため caller の widening に到達しない。 |
| `test_failed_reassignment_propagates_with_or_without_handler` | A | 失敗した再代入後の handler と読み出しに到達する期待。 |
| `test_read_of_missing_value_can_be_resolved` | A | 失敗値の binding を別の resolve 式で読む期待。 |
| `test_force_and_return_user_function_contract_not_bypassed` | B | return の値欠如が関数の runtime 契約検証を迂回した。 |
| `test_thunk_potential_contract_checked_for_value_and_no_value` | B | force 中の値欠如が Thunk の潜在 failure 契約の検証を迂回した。 |
| `test_left_associative_chain_stops_at_failure` | A | 内側の加算の失敗で外側の加算が走らないことは維持。binding が作られる期待が旧仕様。 |
| `test_scalar_length_boundaries` | A | StringOverflow の記録は維持。失敗した初期化が binding を作る期待が旧仕様。 |
| `test_all_sample_baselines` | A | サンプルの旧構文と binding 回復用の警告期待。式形式は発生可能性を保持する。 |
| `test_dynamic_writes_disambiguate_repeated_source_sites` | A | 最初の失敗した初期化で停止。独立した div を2回使えば動的 write ID を比較できる。 |
| `test_cli_missing_value_read_is_nonfatal` | A | CLI は初期化失敗で終了コード1。次の読み出しには到達しない。 |
| `test_uninitialized_read_propagates_causal_missing_value` | A | local 初期化で停止するため caller まで3件の未完遂記録を作る期待が旧仕様。 |
| `test_missing_value_is_passed_through_function_argument_and_return` | A | 引数で停止し、仮引数・return・caller binding の flow は発生しない。 |
| `test_skipped_builtin_does_not_run_after_missing_argument` | A | 引数で停止し、外側 builtin 結果の binding write は生じない。 |
| `test_unrelated_successful_return_is_not_labelled_as_missing_value` | A | 無視する仮引数でも実引数が欠けると関数は呼ばれない。 |
| `test_repeated_failure_events_keep_independent_operand_snapshots` | A | 最初の return で停止。独立した式文で同じ operand のスナップショットを比較できる。 |
| `test_nested_calls_and_repeated_executions_retain_distinct_locations` | A | 最初の return で停止。独立した式文で異なる call ID を検証できる。 |
| `test_standard_demo_runs_scene_3` | A | Scene 3 の式形式の静的 failure 集合には DivideByZero が残る。 |
| `test_unresolved_multiple_events_and_incomplete_bindings` | A | 初期化で停止するため2件目のイベントは発生しない。 |
| `test_samples_outputs_and_warnings` | A | Scene 3 の警告期待が旧 binding 回復の差し引きを前提にする。 |
| `test_conditional_failure_is_latent_until_each_force` | A | 最初の force の結果を初期化に使うため2回目に到達しない。 |
| `test_creation_force_call_and_repeated_evaluation` | A | use の return が force の結果を要求するので2回目の call に到達しない。 |
| `test_force_value_and_pending_user_function` | A | 正常値と pending を共存させるには failure を独立した式文で発生させる。 |
| `test_return_ends_body_and_no_value_cause_reaches_initializer` | A | 関数の return が停止し、caller の初期化結果と後続の出力は生じない。 |
| `test_value_and_unit_with_pending` | A | print の引数で停止するため正常値・Unit の return に到達しない。 |
| `test_reassignment_and_recovery` | A | 失敗した文字列再代入は旧値を保持。値の回復は RHS の式形式で行う。 |

## 失敗した実引数

以前は失敗した実引数を仮引数に束縛できたため、callee が第1・第2引数を返す場合、無視する場合、別の関数へ中継する場合、Thunk に保存する場合の原因選択を個別にテストしていた。現在は最初の実引数の値欠如で停止する。これらを test_failed_argument_recovery.py のパラメータ化したテストに統合し、callee のフレームが作られないことと原因 ID を確認する。force の直後に代替値を生成した場合の型変換、identity と ignore への引き渡し、pending を伴う正常引数、caller の実行時契約は別々に検証する。

## 書き込み履歴と handler のスコープ

旧 LatestWriteTests の最後の書き込み選択、後続 resolve による再試行、成功代入による回復資格の消去、複数 handler による同じ書き込みの順次処理は、binding に失敗値を保存しないため到達しない。AssignmentRecoveryTests は旧値の保存、再評価した別イベント、同一 ID の種類を持つイベントの区別、呼び出しフレームごとの所有権、force の再評価を検証する。ResolveTests は直接の原因、引数が先に停止する場合、handler 中と終了後の因果関係、部分的な警告、値の widening、fatal なホストエラーの区別を担当する。旧構文の共通宣言領域は廃止し、ResolveStatementScopeTests で各 handler 内の宣言と外側の binding の可視性を検証する。

## 関数内の resolve と代替値

旧 NoValue のテストで使った「値欠如の仮引数からの最終書き込みが成功するか」という証明は、仮引数への束縛前に実行が止まるため不要になった。コピー、identity、Thunk のスナップショットから代替値を返せる経路と、それぞれで失敗した実引数が callee に届かない経路を同じ入力表で検証する。local resolve の旧 latest-write 選択については、独立イベントを扱う AssignmentRecoveryTests と、同名の local を含む複数 call の所有権・部分 handler・generic の条件付き契約を扱う LocalResolveTests に分けた。

## 変更ファイル一覧

`4cf3a9f` からの差分（45 ファイル）。

- `README.md`
- `docs/execution_causal_graph.md`
- `docs/missing_value_test_migration.md`
- `ginger/eval.py`
- `ginger/scripts/Scene_4.ginger`
- `ginger/scripts/Scene_5.ginger`
- `ginger/scripts/Scene_6.ginger`
- `ginger/typecheck.py`
- `tests/test_builtin_bridge.py`
- `tests/test_builtin_value_contract.py`
- `tests/test_call_frames.py`
- `tests/test_call_inference.py`
- `tests/test_comparison_api.py`
- `tests/test_conditional_failures.py`
- `tests/test_consumer_value_contract.py`
- `tests/test_contract_violation.py`
- `tests/test_enumeration_blocks.py`
- `tests/test_execution_causal_graph.py`
- `tests/test_execution_result.py`
- `tests/test_failed_argument_recovery.py`
- `tests/test_failed_reassignment.py`
- `tests/test_failure_contract.py`
- `tests/test_failureset.py`
- `tests/test_float_finite.py`
- `tests/test_float_underflow.py`
- `tests/test_function_locals.py`
- `tests/test_general_unary_minus.py`
- `tests/test_generic_failureset.py`
- `tests/test_generic_sigtype.py`
- `tests/test_integer_overflow.py`
- `tests/test_local_resolve.py`
- `tests/test_missing_value_error.py`
- `tests/test_nested_resolve_contract.py`
- `tests/test_resolve.py`
- `tests/test_resolve_expression.py`
- `tests/test_resolve_novalue.py`
- `tests/test_resolve_statement_scope.py`
- `tests/test_return_force_runtime.py`
- `tests/test_statement_continuation.py`
- `tests/test_string_add.py`
- `tests/test_thunk_contract.py`
- `tests/test_thunk_syntax.py`
- `tests/test_thunk_value_contract.py`
- `tests/test_unary_minus.py`
- `tests/test_uninitialized_reads.py`
