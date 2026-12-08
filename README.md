# Ginger

Ginger は、Python で実装された独自のプログラミング言語処理系です。AI と人間が設計意図を共有し、関数の宣言・実装・失敗の可能性を記録することを目指しています。

現在は開発途中で、仕様も一部未確定です。この README は現時点の実装状況を記録したもので、すべての挙動を将来も維持する正式仕様ではありません。

## ソースコードで使用できる文字

識別子、キーワード、数値リテラル、演算子、構文記号、空白・改行には、既存の文法で認めた ASCII 文字だけを使用できます。数値の数字は `0`〜`9` です。構文中の非 ASCII 文字は字句解析エラーになり、Unicode 正規化や全角・半角変換は行いません。

`//` から行末までのコメントには、日本語や絵文字を含む Unicode 文字を記述できます。
## String 型

標準型の `String` は、0〜65,535 個の Unicode スカラー値を順に保持する不変の値です。正規化は行いません。たとえば「👩‍💻」は 3 スカラー値です。

```ginger
var message: String = "こんにちは🍮"
message = "Goodbye"
let url: String = "https://example.com"
```

リテラルはダブルクォートで囲み、1 行で記述します。内部の `//` は値の一部です。使用できるエスケープは `\"`、`\\`、`\n`、`\t`、`\r` の 5 種類です。制御文字とサロゲートの直接記述は禁止し、空白の直接記述は半角・全角スペースに限ります。不正な表記は `SyntaxError`、エスケープ解釈後の長さの超過は `TypecheckError` になります。

`var` には再代入でき、`let` への再代入や他の型との暗黙変換は型検査で拒否されます。

`print<String>` は文字列を引用符で囲まずに標準出力へ表示し、末尾に改行を 1 つ追加します。文字列内の改行やタブもそのまま出力します。

```ginger
var message: String = "Hello, Ginger!"
print<String>(message) // Hello, Ginger! と表示
```

`eq<String>("が", "が")` は false です。String は Equatable を実装し、Unicode スカラー値の列を正規化や大文字・小文字の変換なしで比較します。String に Ord はありません。

```ginger
var message: String = "Hello" + " World"
print<String>(message) // Hello World
```

`String + String` は `add<String>` と同じ処理です。元の値とスカラー値の順序を保ち、暗黙の切り詰めや正規化は行いません。各連結の結果が 65,535 Unicode スカラー値を超えると、値を生成せず `StringOverflow` が発生します。短いリテラル同士でも静的な failure 契約には常に `StringOverflow` が含まれ、既存の `resolve` で回復できます。

## 型パラメータの構文

型パラメータの宣言と型引数の指定には、`<...>` を使用します。
関数名の直後に型引数を書きます。

```ginger
type Box<T>

sigtype Deferred<T> -> T {
    failure { Never }
}

sig identity<T>(T) -> T {
    failure { Never }
}

func identity(x: T) {
    return x
}

var result: Int = identity<Int>(10)
var delayed: Thunk<Deferred<Int>> = thunk(10)
```

`<T>` は型パラメータの宣言、`<Int>` は使用時の型引数指定です。値の引数は引き続き `(...)` で表します。
`sigtype Deferred<T> -> T` は値の引数を取らない契約で、`sigtype Deferred<T>() -> T` と同義です。
型パラメータと変数の宣言型はいずれも省略できません。型を推測できても宣言は省略しない方針です。

旧記法の `[...]` は構文エラーです。
また、中置比較演算子の文法はまだ実装されていないため、`<` / `>` と比較演算の衝突対策は比較演算子の実装時に仕様化します。

## 実行方法

プロジェクトルートで、Python 3.10 以降を使って実行します。現行コードは Python 標準ライブラリを使用しています。

```sh
python3 -B -m ginger.main
```

このコマンドは標準デモとして `ginger/scripts/Scene_3.ginger` を実行します。`ginger.main` では入力ファイルを引数で選択できません。`-B` は Python のバイトコードキャッシュ生成を抑止します。

標準出力には次の2行が表示されます。

```text
-1
0.0
```

標準エラーには、`FloatOverflow` と `FloatUnderflow` の可能性を示す静的警告が1件表示されます。

```text
warning[UNHANDLED_FAILURES]: unhandled failures: FloatOverflow, FloatUnderflow
```

実行時には `div(1.0, 0.0)` で `DivideByZero` が1件発生し、`resolve` で回復されます。履歴には回復済みのイベントが残り、終了時の未解決イベントは0件、終了コードは `0` です。

別のサンプルは Python API から実行できます。次の例もプロジェクトルートで実行します。

```sh
python3 -B - <<'PY'
from pathlib import Path
from ginger.pipeline import run

run(Path("ginger/scripts/Scene_7.ginger").read_text(encoding="utf-8"))
PY
```

Scene 1〜7 は実行可能です。Scene 1 は IntegerOverflow の未処理警告が2件と DivideByZero / FloatOverflow / FloatUnderflow の警告が1件、Scene 3 は FloatOverflow / FloatUnderflow が1件、Scene 7 は IntegerOverflow が1件出ます。Scene 2・5・6 には未処理警告はありません。Scene 4 は現在 `1`、`2`、`123` を出力し、IntegerOverflow の静的警告が2件、実行時の未解決イベントが1件あります。上の Scene 7 の例は、標準出力へ `-2`、`-2`、`3` の順に出力します。警告は標準エラー出力へ `warning[UNHANDLED_FAILURES]: unhandled failures: IntegerOverflow` と表示され、実際の failure は発生しません。

## 名前付き計算契約 `sigtype`

`sigtype` は、引数型・戻り値型・failure 条件の組に名前を付けるトップレベル宣言です。

| 宣言 | 役割 |
| --- | --- |
| `type` | 具体型の名前を登録する |
| `sigtype` | 計算契約に名前を付ける |
| `sig` | 関数名に計算契約を結び付ける |
| `func` | 関数の処理を実装する |

```ginger
sigtype Calculation(Int) -> Int {
    failure { IntegerOverflow }
}
sig calculate: Calculation
func calculate(x: Int) {
    return add<Int>(x, 1)
}
```

引数は0個以上です。外側の `{}` は必須で、`sig` と同様に failure ブロックを省略できます。省略時と `failure { Never }` は同じ空集合を表します。明示する場合は1要素以上が必要です。引数・戻り値では登録済み具体型を前方参照でき、型変数は `sigtype Identity<T>(T) -> T {}` のように宣言します。値引数が0個の sigtype では `()` を省略できます。

関数の型パラメータは `sig identity<Value>(Value) -> Value {}` のように宣言します。対応する `func` の引数と本体でも同じ名前を使用できます。名前付き契約の型引数は宣言順に対応し、具体型と、その `sig` で宣言した型変数を指定できます。

```ginger
sigtype Identity<T>(T) -> T {}
sig identity<Value>: Identity<Value>
func identity(x: Value) { return x }
var a: Int = identity<Int>(10)
var b: Float = identity<Float>(1.5)
sig intIdentity: Identity<Int>
```

通常のgeneric関数では、呼び出すたびにすべての型引数を宣言順に指定します。宣言側はソースの `sig` または Catalog の `"type_params": ["T"]` で型パラメータを定義します。標準Catalogの `add<Int>(1, 2)` や `print<Int>(1)` にも適用します。値引数は指定された型へ安全にwideningできます。戻り値にだけ現れる型パラメータも指定できます。演算子はオペランドから型を解決し、intrinsicの `thunk(expr)` と `force(t)` は専用規則で検査します。

Thunk の型注釈には具体化済みの契約を指定します。具体化時に `require` を検証し、成立する条件付き failure だけを潜在 failure に含めます。

```ginger
sigtype Deferred<T>() -> T { failure { Never } }
var a: Thunk<Deferred<Int>> = thunk(10)
var b: Int = force(a)
```

同じプログラムには、同名の `sigtype` も、正規化した契約が完全に一致する別名の `sigtype` も登録できません。引数の個数・順序、再帰的な型引数、戻り値、Thunk の契約名、条件付き failure、`require` が比較対象です。型変数の一貫した改名や failure 要素の並べ替えでは別契約になりません。FailureSet は展開して比較するため、集合名と個別列挙でも重複し得ます。failure 集合が真の部分集合なら、両方の契約を登録できます。

`sigtype` の名前は標準 Catalog を含む具体型および TypeGroup と共有できません。関数・Guarantee・FailureSet は別の名前空間です。既存の `sig` と同じ契約も登録できます。

`sig name: Calculation` は登録済みの契約を関数に適用します。契約は後で宣言しても構いません。未登録名はコンパイルエラーです。従来の直接指定形式も使用でき、どちらも同じ規則で `func` を検査します。同じ契約を複数の関数で共有できますが、関数ごとの `sig` は1つです。同じ契約の再指定や直接指定との併用もエラーになります。

契約の宣言から値や呼び出し可能な関数は生成されません。引数0個の具体化済み契約は Thunk の型注釈に指定できます。

## 処理フロー

`ginger/pipeline.py` が処理をまとめています。

```text
ソース → parse → lower → typecheck → eval
```

1. `parse`: 字句解析・構文解析を行い、AST（構文木）を生成します。
2. `lower`: 中置演算子式を `add`・`sub`・`mul`・`div`、単項マイナスを `neg` の呼び出しへ変換します。
3. `typecheck`: 標準 JSON catalog とソースの宣言を基に、型・宣言の対応・制約、通常ユーザー関数の failure 上限契約、binding の latest write に基づく resolve 資格を検査し、後続 resolve を反映したトップレベルの未処理 failure を警告します。builtin の実装契約には後述の検証境界があります。
4. `eval`: ユーザー定義関数や Python の builtin 実装で評価します。

`compile(src)` は型検査済み AST を返し、`execute(prog)` が評価します。`run(src)` は両方を実行します。型検査の通過だけで、未完成部分を含むすべての実行時契約が保証されるわけではありません。

型検査は現在、通常の `compile → execute` 経路で二重に実行します。compile は Program のみを返し、Symbols / expression_types / resolved_calls を保持しません。さらに型の正規化で AST が再構築されるため、評価開始時に runtime が使用する AST と Symbols に対して再検査し、式の ID に対応する型情報を作ります。再検査の診断は再表示しません。今回は API を維持します。将来、正規化済み Program と検査済み Symbols をまとめた compile 結果を execute へ渡せば再利用できます。

## 現在確認できる主な機能

| 機能 | 現在の範囲 |
|---|---|
| `let` / `var` | 型注釈付きの変数宣言。再代入は `var` のみ |
| Int / Float | 数値リテラル、加減乗算、Float 除算、`neg`、`toFloat` |
| Bool / Ordering / Slope / Unit | 比較結果、出力、値を返さない処理 |
| `sig` / `func` | 関数の型宣言と実装を分け、引数と戻り値を検査 |
| `guarantee` | 操作能力や能力要件の契約（現在はメソッド宣言のみ対応） |
| `impl` | 操作能力の実装と契約検証（現在は内部 catalog / AST 専用） |
| `register` | TypeGroupへの所属型の追加（演算能力は追加しない） |
| `typegroup` | concrete type identity の集合と `require T in Group` による所属検査 |
| `failureset` | 発生可能なfailureの集合（型引数・条件付きfailureに対応） |
| `failure` / `resolve` | 無条件・guarantee 条件付きの failure 上限契約、latest write の具体的 failure 集合に基づく資格検査、未処理警告。resolve はトップレベルと関数 local の var に対応 |
| `Thunk` / `thunk` / `force` | 式の遅延評価と強制評価 |
| 標準 JSON catalog | 数値演算・変換・比較・出力・遅延評価の宣言を自動注入 |

### ソースと内部 builtin の境界

`builtin` は処理系内部専用で、Ginger ソースから直接指定できません。`sig` 内の `builtin` 節、および現在 builtin 対応付けのみを扱う `impl` 宣言は、実行前の構文解析で拒否します。`guarantee`、`register`、`require` と builtin 指定のない `sig` は引き続き利用できます。ユーザー定義 impl の将来の仕様は未決定です。

JSON catalog の guarantees / impls / sigs と builtin ID は維持し、標準演算・型推論・generic dispatch・failure 契約は従来どおり機能します。catalog loader と内部生成 AST は共通の宣言登録・検証経路を利用します。Python からの AST 直接構築や宣言登録 API は信頼された処理系内部の入口であり、ソースの builtin / impl 禁止規則の対象ではありません。ただし register の登録先は内部 AST / catalog でもTypeGroupに限定します。以下の custom builtin / 独自 builtin sig / impl に関する記述も、この内部機構の契約を説明するもので、Ginger の公開構文や builtin ID の公開 API を定めるものではありません。

## 型・変数・式

通常の整数リテラル `123` は Int、suffix を直接付けた `123i64` は Int64 です。`1.0i64` は無効です。範囲外リテラルは静的に拒否します。仮数の整数部分は `0` または `[1-9][0-9]*` です。Int・Int64・Float ともに先頭ゼロは構文エラーで、負号が付いてもこの規則は同じです。正しい表記の整数が型の値域を超える場合は、Python の整数文字列変換設定にかかわらず TypecheckError になります。

| 型 | 範囲 |
|---|---|
| Int | `-(2^53 - 1)` ～ `+(2^53 - 1)`（±9,007,199,254,740,991） |
| Int64 | `-(2^63 - 1)` ～ `+(2^63 - 1)`（±9,223,372,036,854,775,807） |
| Float | 有限の IEEE 754 binary64（正規化数・非正規化数・±0.0） |

Int は、すべての有効な値を binary64 Float へ整数精度を失わず変換できる安全整数型です。Int64 は通常の signed 64-bit と異なり `-2^63` を含まない対称範囲で、最小値の negation も最大値に収まります。負数は `-1` / `-1i64` と書けます。既存の `(-1)` / `(-1i64)` も有効です。

| 暗黙変換 | 許可 |
|---|---|
| Int → Float | OK（有効な Int は精度損失・値域 overflow なし） |
| Int → Int64 | OK |
| Int64 → Float / Int | NG（小さい値でも禁止） |
| Float → Int / Int64 | NG |

トップレベル変数には明示的な型注釈が必要です。widening は変数初期化・再代入・具体型の関数引数・return の使用境界で行います。`var x: Int = 1` から `var y: Int64 = x`、`var z: Float = x` に変換しても、元の x の宣言型は Int のままです。runtime でも宣言型を保持し、Python int から Int / Int64 を推測しません。

3型は別の型です。sig / func の構造照合は厳密なままで、`Thunk<DeferredInt> → Thunk<DeferredInt64>` などの generic variance は導入しません。実引数には指定した仮引数型への安全な widening を適用します。`toFloat` は引き続き `Int → Float` 専用です。

Int64 に提供する capability は `Negatable`・`Printable`・`Equatable`・`Ord`（neg、print、eq、cmp / balance / slope / lt / gt）のみです。add / sub / mul / div は未対応です。

標準 Int の **add / sub / mul は結果を範囲検査**し、Int 範囲外なら `RaisedFailure(FailureId.IntegerOverflow)` を送出します。範囲外の結果を変数や関数の戻り値へ渡しません。Int64 への自動昇格・wraparound・clamp・saturation は行いません。戻り値型は常に Int です。neg は対称範囲内に収まるため IntegerOverflow を持ちません。

範囲外リテラル（例: `9007199254740992`、`9223372036854775808i64`）は従来どおり静的エラーです。有効な入力から演算した結果の超過だけが runtime の IntegerOverflow になります。Int → Float / Int64 widening 自体に failure は追加しません。`toFloat` にも FloatOverflow はありません。

Float は整数部分に指数を付けるか、小数点と1桁以上の数字を使います。小数点の前の整数部分は省略でき、小数部の後に指数を付けられます（例：`.5`、`-.5`、`.5e2`）。指数の先頭ゼロは許可します（`1e03`）。exponent は `("e" | "E") ("+" | "-")? digits` です。`1e3`、`1E3`、`1e+3`、`1e-3`、`1.5e-3` はすべて Float で、`1e3` は `1000.0` と同じ値です。`1` は引き続き Int、`1i64` は Int64 です。`var x: Float = 1` は widening、`var x: Float = 1e0` は最初から Float です。先頭の符号は token に含めず、負数は `-1e3` と書けます。`1e-3` 内の `-` は unary minus ではなく exponent sign です。`-1e-3` は unary minus と FLOAT token `1e-3` に分かれます。`1e` / `1e+` / `1e-`（大文字 E も同様）は `Float exponent requires digits` で拒否します。`1e + (-3)` / `1e - 3` / `1e -3` / `1e + 3` も `1e` が不完全なので無効です。空白を除去したり identifier として再解釈したりしません。`.` / `1.` / `.e3` / `1.e3` / `1e3i64`、hex float、Float suffix は受理しません。

**表現できることと、その型で許容することは別である。** Int と Float は、表現可能な値をすべて受け入れる型ではなく、精度特性と演算結果を予測しやすい通常の数値領域に限定した実用数値型です。Int は安全整数範囲、Float は有限の正規化 binary64 と符号付きゼロに限定します。

Float の正常値は exact Python float の有限値です。正負の非正規化数（subnormal）と ±0.0 も許容し、NaN と ±Infinity は拒否します。通常の binary64 の丸め誤差は有限精度の演算として許容し、暗黙の補正はしません。`add<Float>(0.1,0.2)` は `0.30000000000000004`、これと `0.3` の eq は false、cmp は Left のままです。

リテラル `5e-324`、`-5e-324`、`1e-308`、`0.0`、`-0.0`、`0e-400` は有効です。元の十進数が非ゼロなのにゼロへ丸められる `1e-400` と `-1e-400` は `Nonzero Float literal must not round to zero` の静的エラーです。parser が保持する FloatLit の元表記から仮数部の非ゼロ桁を検査するので、正確なゼロである `0e-400` は拒否しません。`1e400` は `Float literal must be finite` で拒否します。不正なリテラルは runtime failure ではなく resolve 対象外です。exponent 構文と不正形式の拒否規則は従来どおりです。

標準 Float の add / sub / mul / div は非有限な演算結果に FloatOverflow を送出します。**FloatUnderflow** は mul / div の数学的に非ゼロの結果が binary64 への丸めで ±0.0 になる場合だけです。数学的な結果とは、保持済みの binary64 オペランドを正確な実数として演算した結果であり、元の十進数表記の無限精度値ではありません。非ゼロの subnormal 結果は正常値です。通常の丸め誤差とは異なり、非ゼロからゼロへの消失を failure として明示します。

mul は両入力が非ゼロで結果がゼロ、div は分子・分母が非ゼロで結果がゼロの場合に Underflow を検出します。ゼロの乗算とゼロ分子の除算は正常で、div は除数が ±0.0 なら DivideByZero を優先します。有限 binary64 は最小正非正規化数の整数倍なので、add / sub の正確な非ゼロ結果はゼロに丸められません。add / sub / neg に Underflow の宣言はありません。

failure は既存の FailureEvent と NoValue を経て処理され、失敗 write は既存値または未初期化状態を保持します。resolve で明示的に回復でき、回復済みイベントも履歴に残ります。

```ginger
var x: Float = mul<Float>(5e-324,0.5)
resolve x {
    FloatUnderflow { x = 0.0 }
}
print<Float>(x) // 0.0（静的には未処理 FloatOverflow の警告が残る）
```

**generic 演算の failure 契約:** add / sub / mul は `failure { IntegerOverflow when T in BoundedArithmetic }` と `failure { FloatOverflow when T in FiniteArithmetic }` を公開し、mul だけが `failure { FloatUnderflow when T in FiniteArithmetic }` を追加します。T = Int なら `{IntegerOverflow}`、T = Float の add / sub は `{FloatOverflow}`、mul は `{FloatOverflow, FloatUnderflow}` です。add はさらに `StringOverflow when T in BoundedString` を宣言し、標準の BoundedString には String が所属します。div は `{DivideByZero, FloatOverflow, FloatUnderflow}` を公開します。引数式の failure は別途合算します。FiniteArithmetic / BoundedArithmetic は TypeGroup であり、演算能力とは独立し、標準登録は Float / Int のみです。Int64 算術は未対応です。

`ginger/builtin.py` の `INT_ARITHMETIC_FAILURES`・`FLOAT_ARITHMETIC_FAILURES` と `builtin_failure_contract` は、`core.int.add/sub/mul` と `core.float.add/sub/mul/div` が実際に送出する failure の runtime 検証に引き続き使用します。caller-visible な条件付き宣言と Python 実装の契約は別に保持します。条件付き宣言に表現されていない実装由来 failure は、選択された具体実装から静的 effect に合算し、generic 本体では同じ guarantee / method に登録された実装だけを保守的に合算します。式全体の effect には引数評価の failure も含むため、Float binding の initializer でも、その引数が IntegerOverflow を起こす式なら resolve の対象に指定できます。

型に基づく契約なので `add<Int>(1,2)` も IntegerOverflow の可能性を持ちます。値に基づく除外はしません。resolve 資格検査、関数の `inferred_failures ⊆ declared_failures` 検査、failureset、Thunk の latent failure に統合しています。余分な failure をユーザー関数が宣言する既存ルールは維持し、その宣言は呼び出し側でも有効です。

```ginger
sigtype DeferredInt() -> Int { failure { IntegerOverflow } }
var t: Thunk<DeferredInt> = thunk(mul<Int>(9007199254740991, 2))
var x: Int = force(t)
resolve x {
    IntegerOverflow {
        x = 1
    }
}
print<Int>(x)
```

return 式でもgeneric呼び出しには型引数が必要です。戻り値にのみ型パラメータを使う関数も `make<Int>()` のように呼び出します。

整数生成経路の監査結果:

| 経路 | 保証・制約 |
|---|---|
| Int / Int64 literal | 静的範囲検査 |
| 標準 Int add / sub / mul | 範囲内の Int を返すか IntegerOverflow を送出 |
| Int / Int64 neg | 有効入力では対称範囲内。failure なし |
| その他の標準 builtin | div / toFloat は Float、cmp / balance は Ordering、slope は Slope、eq / lt / gt は Bool、print は Unit。整数を新規生成する他の標準 builtin はない |
| 変数・引数・return・Thunk | 具体的な静的 TypeRef により、read / argument / write / return / force の consumer 境界でも検証 |
| 独自 builtin sig / impl | argument / return 境界で標準型の representation / 値域を検証。不正な値は ValueContractViolation |
| Python API の直接呼び出し | Cell / 外部 environment の注入などは全面検証しない |

内部 catalog / AST で構築した独自 builtin sig は自身の failure 宣言を維持し、Python 実装から自動推論しません。例えば標準 `core.int.add` を直接参照する独自 sig でも、呼び出し側へ IntegerOverflow を公開する責任は宣言側にあります。標準実装 ID を参照しただけで標準の conditional contract を自動付与しません。runtime の標準算術結果検査は実行され、alias 自身の契約にない failure を送出した場合は FailureContractViolation になります。Float 実装の alias も、add / sub は FloatOverflow、mul / div は FloatOverflow / FloatUnderflow、div はさらに DivideByZero の宣言を自身で持つ必要があります。

builtin return validation は Int / Int64 の exact Python int と範囲、Float の exact Python float と有限であること、Bool、Ordering、Slope、Unit を検証します。Float の型違い（int / bool / None / float subclass など）は `wrong_python_type`、NaN / ±inf は `non_finite` reason の ValueContractViolation です。subnormal は builtin / custom builtin 戻り値、初期化・再代入・読み出し、関数引数・戻り値、Thunk / force、外部実行 API の各境界で正常値です。ValueContractViolation は fatal で FailureEvent を作らず、resolve 不可、不正値を公開せず、`ExecutionResult.value_contract_violation` に記録します。登録済みの Box / Pair などの opaque 型は従来どおり通過します。String は Python の str と型が完全に一致し、スカラー値の範囲と長さを満たすことを検証します。

Phase 3C では custom builtin の `Thunk<SigTypeName>` return を後述の handle adapter で internal value に戻した後、Phase 2.5 の共通 `validate_runtime_value` を適用します。`isinstance(value, ThunkValue)` を要求し、保存された `potential_failure_contract` が公開 TypeRef の `latent_failures` 以下であることを、正規化済み FailureSet の包含関係で検証します。外形違反は `wrong_python_type`、保存契約の超過は `contract_mismatch` の ValueContractViolation です。内部式はこの時点では評価しません。

`force` は既存の実 failure 契約検証後、Value の場合だけ具体化済み result TypeRef で同じ validator を適用します。標準6型の成功値を検査し、NaN / ±inf などを caller・assignment・後続処理へ公開する前に fatal に停止します。NoValue は検査対象外です。診断 snapshot は expected TypeRef、Python type、安全な値表現、reason、call ID と境界を保持し、force は `boundary_kind="thunk"`、`implementation="force"` で識別します。nested Thunk は force ごとに一層だけ外形と保存契約を検査し、内側の式を先行評価しません。ThunkValue は result TypeRef を保持せず、force 式の静的型と call frame の type binding による既存の型置換を正本にします。generic T も Python 値から推測しません。Box / Pair / MissingType などを result に持つ Thunk も外形と保存契約は検査しますが、opaque payload の representation は検査しません。

Phase 3A では runtime value contract を producer / consumer 双方で検証します。共通の `prepare_typed_value` は source TypeRef の検証 → widening → target TypeRef の検証を行います。`Int -> Float` / `Int -> Int64` の変換規則は変更せず、範囲外 Int や Bool-as-Int が変換により正常値になる前に停止します。`numeric.widen_value` は pure conversion helper のままです。

checked identifier は expression の静的 TypeRef で読み出しを検証します。builtin / custom builtin / user function は全 argument の準備後にだけ実行し、parameter Cell に不正値を保存しません。引数式の評価順は従来どおり左から右です。user function の正常 return、typed Cell の初期化・再代入・resolve recovery も同じ preparation を通します。resolve は保存成功後に回復を確定し、違反時は既存 failure history を保持します。UninitializedBinding は従来どおり read 時の EvalError、真の NoValue は ordinary value validation の対象外です。

期待型は型検査が記録した expression / assignment target、resolved parameter / return、宣言の TypeRef を正本にします。generic は retained call frame の bindings で具体化し、Python 値・implementation ID・`Cell.typ` metadata から型を推測しません。NaN / ±inf などは print の出力、comparison / arithmetic の実行、custom consumer implementation の呼び出しより前に停止します。consumer 違反も FailureEvent を作らず resolve 不可の fatal `ValueContractViolation` です。既存の immutable snapshot と reason を使い、boundary は `value_read` / `call_argument` / `binding_write` / `function_return` / `force_argument` で区別します。

force 開始時にも concrete public Thunk TypeRef により外形と saved failure contract の subset を再検証し、違反時は保存式を実行しません。従来の force 終了時の failure / success validation も維持します。capture 環境は deep validation しませんが、保存式内の checked identifier read にも検証が働きます。low-level host fixture が captured environment の entry を不正な payload / 異なる `Cell.typ` を持つ新しい Cell に置換しても、後続の checked read は静的型に対する違反を検出します。nested Thunk は従来どおり force ごとに一層ずつ評価します。

保証対象は通常 API (`run()` / `execute()` / `eval_program()`) と正式 custom builtin extension を使用する checked evaluation です。Box / Pair / MissingType などの opaque payload は再帰的に検証しません。canonical standard return / parameter として使用する境界では共通 validator が働きます。

直接 `call_builtin()` / `widen_value()` / `eval_expr()` / `_eval_program_with_context(...)`、外部 environment 注入、Cell / Value / ThunkValue constructor、unchecked AST は caller responsibility の low-level API です。ExecutionResult 返却後も payload 内部の mutation は保証対象外です。Phase 3A は custom Python implementation 自体の I/O や mutation を sandbox / rollback しません。Phase 3B は Cell / ThunkValue の field binding を frozen にしますが、captured env の deep copy / isolation、AST mutation 防止、opaque alias 制御、ExecutionResult deep copy は Phase 3D 以降の課題です。検証済み AST の改変や任意に構築した保存式の整合性は Phase 3A で保証しません。

```ginger
let initial: Int = 1
var x: Int = (initial + 2)
x = (x * 3)
print<Int>(x)
var y: Float = div(toFloat(x), 2.0)
print<Float>(y)
var negative: Int = neg<Int>(x)
print<Int>(negative)
```

この例の評価結果は `9`、`4.5`、`-9` です。実行前に、Int 算術の IntegerOverflow 警告が2件と、未処理の `div` 呼び出しに対する DivideByZero / FloatOverflow / FloatUnderflow 警告が1件表示されます。

- 中置演算は `a + b` のように使用できます。`*`・`/` は `+`・`-` より優先され、同じ優先順位では左から結合します。括弧で評価順序を指定できます。
- `(x)` や `(f())` は通常の括弧式として使用できます。
- 単項マイナスは `-x`、`-f(x)`、`-(a + b)`、`-toFloat(x)` のように一般の operand に使用できます。initializer、assignment、return、関数引数 `f(-x)`、括弧式、式文の先頭から開始できます（式文の型制約は従来どおりです）。
- `-x` は `neg<Int>(x)` と同じ call に lower され、型・Negatable guarantee・dispatch・failure contract・argument / return validation を共有します。`neg` は引き続き使用可能です。標準では Int / Int64 / Float に対応し、新しい数値型や算術処理はありません。operand の failure はそのまま伝播し、neg を実行しません。signed zero も既存 neg のままです。
- unary minus は binary arithmetic より強く結合します。`-x * y` は `(-x) * y`、`-x + y` は `(-x) + y` です。
- binary operator の RHS を bare unary minus で開始できません。`1 + -1` / `1 - -1` / `1 * -1` / `1 / -1` は無効です。`1 + (-1)` / `1 - (-1)` / `1 * (-1)` / `1 / (-1)` を使い、負値の expression boundary を括弧で明示します。変数でも同様で、`a+-b` / `a--b` / `a*-b` / `a/-b` は空白の有無にかかわらず無効です。`8.0 / (-2.0)` は `-4.0` になります。
- `--x` / `- -x` は無効です。二重否定には `-(-x)` または `neg<Int>(neg<Int>(x))` を使います。
- `print<Int>(-1)` と `print<Int>(neg<Int>(1))` はどちらも `-1` を出力し、`print<Float>(toFloat(-9007199254740991))` も有効です。
- 手動確認: `Scene_180.ginger` は基本式と数値境界、`Scene_181.ginger` は neg 等価性・優先順位、`Scene_182.ginger` は意図的な binary RHS SyntaxError、`Scene_183.ginger` は exponent sign を確認します。
- 除算は標準では Float 引数を要求します。`div(1, 2)` は両引数を Float に変換して実行します。
- Bool 値は現在 `eq`・`lt` などから得ます。`true` / `false` のリテラルはありません。
- Unit の実行値は Python の `None` です。トップレベルの式文は Unit を要求しますが、関数本体では非 Unit の式文も通るという不一致が残っています。

### Comparison API

| API | 意味 | 戻り値 |
| --- | --- | --- |
| `cmp<T>(a, b)` | raw comparison（低レベルの比較結果） | Ordering |
| `balance<T>(a, b)` | larger side（天秤上で大きい値がある側） | Ordering |
| `slope<T>(a, b)` | left-to-right change（左から右への値の変化） | Slope |
| `eq<T>(a, b)` | equality（等しいか） | Bool |
| `lt<T>(a, b)` | less-than（左辺が小さいか） | Bool |
| `gt<T>(a, b)` | greater-than（左辺が大きいか） | Bool |

| API | a > b | a = b | a < b |
| --- | --- | --- | --- |
| cmp | Left | Flat | Right |
| balance | Left | Flat | Right |
| slope | Falling | Flat | Rising |
| eq | false | true | false |
| lt | false | false | true |
| gt | true | false | false |

`balance<Int>(2,1)` の `Left` は左が重いこと、`slope<Int>(2,1)` の `Falling` は左から右へ値が減ることを示します。
同じ大小関係を異なる意味で表した結果です。`cmp` は既存 semantics を保ち、低レベルで中立的な comparison primitive として引き続き利用できます。

`Ord extends Equatable` を実装する型では、`eq<T>(a,b)` は `cmp<T>(a,b)` を1回呼び、検証済みの Ordering が Flat のときだけ true を返します。
独自の Ord 型でも親の登録は明示的に必要です。内部 Catalog で Equatable の eq に `core.ord.eq` を登録すると、同じ型の Ord.cmp から等値比較を導出します。独立した eq と Ord の併用は型エラーです。
Equatable 制約だけを持つ generic 関数も、具象型に応じて同じ実装を選びます。導出された eq は、cmp の sig に宣言された failure を含めて cmp の failure 契約を引き継ぎます。条件付き failure は型引数と制約に応じて具体化されます。String など Equatable 単独の型は自身の eq を使い、cmp の failure は加わりません。

`balance` / `slope` / `gt` / `lt` は既存 `Ord.cmp` impl を共有し、追加 capability や method を要求しません。
Int / Int64 / 非正規化数を含む有限 Float、および custom `Ord.cmp` impl と generic dispatch に対応します。
既存の Int → Int64 / Float widening を維持し、Int64 ↔ Float 変換は追加しません。
比較に subtraction は使わず、標準比較は `failure { Never }` です。±0.0 は等値で、NaN / ±Infinity は引き続き拒否されます。

`Slope` は `Ordering` と別の nominal type で、相互の暗黙変換はありません。
内部表現は `("Slope", "Rising" / "Flat" / "Falling")`。`("Ordering", "Flat")` とは型タグで区別します。
variant の global constructor や namespace 構文はなく、print は両型の等値 variant を `Flat` と表示します。
標準・custom builtin の Slope 戻り値は共通 Runtime Value Contract で exact tuple・型タグ・variant を検証し、不正値は fatal な `ValueContractViolation` になります。

手動確認: `Scene_178.ginger` は基本 semantics、`Scene_179.ginger` は整数境界と Float / signed zero を示します。


内部の型情報は、型名と再帰的な型引数を持つ `TypeRef` で表します。型引数の list / tuple 表現が混在していますが、構造比較はそのコンテナの違いを無視します。

Type identity は **name + recursive type arguments** です。`Box<Int> ≠ Box<Float>`、`Pair<Int, Float> ≠ Pair<Int, Int>` として区別します。Thunk の capability / membership identity には参照する sigtype 名が含まれます。

具体型名はコンパイル単位ごとに登録します。トップレベルの `type Bee` は名前だけを宣言します。すべての型宣言を先に収集するので、次のように前方参照できます。

```ginger
sig identity(Bee) -> Bee {}
type Bee
type Butterfly
typegroup Insects { Bee, Butterfly }
```

標準 Catalog は Int、Int64、Float、Bool、Ordering、Slope、Unit、Thunk を事前登録します。標準型を含めて同名の型は再宣言できません。未登録の具体型名は、未使用の関数やネストした型引数の中でも静的エラーになります。通常型は宣言した個数の型引数を必要とします。`type Box<T>` は1個、`type Pair<T, U>` は2個、`type Bee` は0個です。型パラメータ名は宣言内で一意で、具体型名と衝突できません。sigtype 名は通常の型引数には使えません。特殊型 Thunk は値引数が0個の具体化済み sigtype を1つ取ります。

単一の大文字の型変数と Guarantee の `Self` は型名として宣言できません。failure 文脈の `Never` は空集合を表し、型位置の `Never` を使うには `type Never` が必要です。型の宣言だけでは値、コンストラクタ、Guarantee の能力、TypeGroup の所属は生成されません。将来の struct／class もこの登録表を使う想定です。

内部 catalog / AST の `impl` target と、ソースでも利用できる `register` target・`typegroup` member は **concrete identity position** です。ここで concrete identity は、symbolic type variable または contextual `Self` を再帰的な型引数にも含まない TypeRef を指します。

| identity の例 | 上記3か所での使用 |
|---|---|
| `Box<Int>`、`Box<Float>`、`Box<MissingType>`、`Pair<Int, Float>` | 各具体型名を登録済みなら合法 |
| `T`、`Box<T>`、`Box<Box<T>>`、`Pair<Int, T>`、`Self`、`Box<Self>` | 違法 |

内部宣言での `impl Box<Int> guarantees G` の登録は `Box<Int>` にのみ適用し、`Box<Float>` には適用しません。register と typegroup も同じく完全な identity を区別します。`impl Box<T> guarantees G`、`register G { Box<T> }`、`typegroup Group { Box<T> }` は未対応で、宣言時に拒否します。generic / wildcard / constructor-wide impl、generic register、generic typegroup の意味付けはありません。

### Cell / ThunkValue の shallow immutability（Phase 3B）

`Cell` は frozen dataclass の immutable binding record です。`value` / `typ` / `mutable` の field reassignment は拒否します。`Cell.mutable` は binding 名を再束縛できるかを表す metadata で、Cell 自体の変更許可ではありません。language-level reassignment は従来どおり RHS の source validation → widening → target validation 後、新しい Cell で environment entry を置換します。初期化・parameter binding・resolve recovery も新しい Cell を作ります。失敗した初期化は `Cell(UninitializedBinding(...))` ではなく独立した `UninitializedBinding` entry で表現します。`Cell.typ` は inspection / ExecutionResult / tests / diagnostics 用に残し、型判断の正本は checked metadata のままです。

`ThunkValue` も frozen dataclass で、`expr` / `env` / `outer` / `potential_failure_contract` の field binding は変更できません。保存 failure contract は constructor で `FailureId` の `set` / `frozenset` のみを受け取り、canonical `FailureSet`（`frozenset`）へ正規化します。元の mutable set を変更しても保存契約は変わらず、その他の iterable や不正 element は TypeError です。result TypeRef metadata は追加していません。

capture は従来の `env.copy()` による shallow mapping snapshot と immutable Cell の共有です。通常の再代入後も Thunk は capture 時の binding を保持します。FunctionEnv の copy も mapping だけを新しくし、Cell・type_bindings を共有して call_frame_id を保持します。generic retained frame / nested Thunk の型置換と nonmemoized evaluation は変わりません。

これは runtime 全体の deep immutability ではありません。captured environment の mapping contents、FunctionEnv metadata、outer が参照する環境、opaque list / dict / custom object の内部、raw checked AST と child list は引き続き mutable です。`t.env["x"].value = ...` は拒否しますが、`t.env["x"] = Cell(...)` は可能です。標準 scalar の正常 payload は実質 immutable ですが、opaque payload の `.append(...)` 等は妨げません。

Phase 3C では custom builtin に opaque ThunkHandle を渡し、identity return は adapter が元の internal ThunkValue に戻します。host constructor は low-level/internal 用に残ります。frozen 化は constructor input 全体の安全性を保証しません。builtin return / custom call argument / force entry の saved ⊆ public 検査、および identifier / widening / typed write / user return / force success の consumer-side validation は引き続き必要です。tests の mapping replacement や expression result replacement は test-only fault injection であり language semantics ではありません。

ExecutionResult の環境は従来の mapping proxy に加え binding record の fields も immutable ですが、payload は deep frozen / deep copied ではありません。Phase 3D 以降の候補は captured env の read-only 化、FunctionEnv immutable 化、read-only ThunkView、validated Thunk factory、LanguageThunk / ExtensionThunk 分離、raw AST exposure の除去と AST collection immutable 化、outer isolation、opaque payload ownership、persistent environment、deep ExecutionResult snapshot、host force capability です。

### Opaque ThunkHandle / extension adapter（Phase 3C）

正式な custom builtin の Python representation は次のとおりです。callable は従来どおり payload だけを受け取り、RuntimeContext や registry は受け取りません。

| Ginger type | Python implementation の値 |
|---|---|
| Int / Int64 | exact `int`（各範囲内） |
| Float | 非正規化数・符号付きゼロを含む有限 `float` |
| Bool | exact `bool` |
| Ordering | canonical tuple `("Ordering", "Left" / "Flat" / "Right")` |
| Slope | canonical tuple `("Slope", "Rising" / "Flat" / "Falling")` |
| Unit | `None` |
| 登録済みの opaque 型 | raw opaque Python payload |
| Thunk<SigTypeName> | opaque `ginger.extension.ThunkHandle` |

```python
from ginger.extension import ThunkHandle

def identity(t: ThunkHandle) -> ThunkHandle:
    return t
```

ThunkHandle は field を持たない identity-based Python object で、repr は `<ThunkHandle>` です。`expr` / `env` / `outer` / `potential_failure_contract`、Cell、FunctionEnv、retained frame metadata は extension API ではありません。TypeRef や failure contract も公開しません。ThunkValue は runtime internal representation であり、正式 custom builtin の直接の Thunk 引数として渡しません。

全引数の evaluation、source validation → widening → target validation が完了した後、direct Thunk parameter だけを handle に変換します。RuntimeContext の private registry は handle → immutable entry（元の ThunkValue、発行時の concrete public Thunk TypeRef）を保持します。parameter / return 型は checked `resolved_calls` の型を generic frame bindings で具体化したものです。registry は context ごとに空で開始し、entry は追加のみです。ExecutionResult、call frame、failure history、diagnostics へコピーしません。

正常な direct Thunk return は handle の型、current registry membership、issued → expected 型の既存 `typecheck.compatible` 規則を検査して元の ThunkValue に戻し、既存の saved ⊆ public failure contract / runtime value validation を実施します。Int result の handle を Float result に再型付けできません。latent failure の互換性も静的規則と同一です。raw ThunkValue / int / None 等は `wrong_python_type`、手動構築・別 execution の handle は `invalid_extension_handle`、型の不一致は `contract_mismatch` として、`extension_return` 境界の fatal ValueContractViolation になります。FailureEvent は生成せず、実行済み Python side effect は rollback しません。RaisedFailure の経路では return adapter を実行しません。

handle は同一 execution 内で受け取り、Python 側に保存し、別 callable に渡し、後の builtin call から返せます。identity return は capture / frame / saved contract を含め元の internal ThunkValue をそのまま復元します。別 `run()` / RuntimeContext への持ち越しは拒否します。独立して発行された handle が同じ underlying Thunk を表すかは API 契約にせず、Ginger に Thunk equality / identity operation を追加しません。

adapter は direct Thunk 型だけに適用します。nested Thunk は outer handle 1個になり、Ginger `force(...)` が一層ずつ評価します。Box / Pair / MissingType などの opaque payload は再帰変換せず、alias / mutable payload も維持します。内部に raw ThunkValue や ThunkHandle があってもそのままです。opaque payload から取り出した handle を正式 Thunk return として返す際には current registry membership を検査します。

新しい language Thunk の正式 factory、Python host force、result type / public failure contract inspection、serialization、cross-execution transfer は提供しません。作成・評価には Ginger source の `thunk(expr)` / `force(...)` intrinsic を使います。`ThunkValue(...)` constructor と直接 `call_builtin(...)` は low-level/internal responsibility として raw semantics を維持します。これは Python reflection に対する sandbox ではありません。captured env の read-only 化、AST isolation、persistent environment、LanguageThunk / ExtensionThunk 分離も今回の対象外です。

## 関数の宣言と実装

```ginger
sig convert(Int) -> Float {
    failure { Never }
}
func convert(value: Int) {
    return toFloat(value)
}
var result: Float = convert(2)
print<Float>(result)
```

この例は `2.0` を出力します。戻り値型は sig に書き、func には書きません。現在採用している sig / func の対応規則は次のとおりです。

- 同名の `sig` が `func` より先に存在する必要があります。
- 引数数が等しく、各位置の型が型名と再帰的な型引数まで一致する必要があります。
- `Thunk<DeferredInt>` と `Thunk<DeferredFloat>` は異なる型として照合します。
- 引数名は照合に使用しません。sig は引数型のみを持ちます。
- 型変数名の読み替えは行いません。`T` と `U` は同一視しません。
- 位置引数は宣言順に束縛します。genericなユーザー定義関数では `identity<Int>(x: 1)` のように値引数名も指定できます。同名 sig のオーバーロードはありません。
- return の型は sig の戻り値と照合します。return がなければ Unit を要求します。

型変数は `sig identity<Value>(Value) -> Value {}` のように宣言します。型検査では宣言された名前をスコープ内で解決します。

演算子から生成した内部呼び出しでは、すべてのオペランドを安全な widening で受け入れられる一意の型を選択します。

| 同じ T への実引数型 | 推論結果 |
|---|---|
| Int, Int | Int |
| Int, Float（逆順も同じ） | Float |
| Int, Int64（逆順も同じ） | Int64 |
| Int64, Float | 統合不能として拒否 |

直接呼び出しで型引数が不足または超過すると静的エラーになります。

型引数には構造を持つ具体型と呼び出し元が宣言した型変数を指定できます。次の関数を `extract<Int>(box)` と呼び出すと、仮引数は `Box<Int>`、戻り値は `Int` になります。

```ginger
type Box<T>
sig extract<T>(Box<T>) -> T {
}
```

T を宣言した関数の契約では `Box<T>` を使えますが、concrete identity を登録する場所では使えません。

TypeRef の型引数は再帰的に照合します。Thunk の契約名は型変数の推論対象から除きます。

型変数決定後に guarantee / typegroup の要件を検査します。`add<Int64>(1,2i64)` は T = Int64 まで解決した後、Int64 が Addable を持たないため拒否します。Int64 算術は未解禁です。

型検査は呼び出しごとに `Symbols.resolved_calls` へ型変数 binding と置換済み parameter / return TypeRef を保存します。具体型の call は選択実装を持ち、generic 本体の保証メソッド call は必要 guarantee / method を持つ deferred call として保持し、implementation は未確定です。runtime は call-site で解決した `CallFrame.type_bindings` から本体の symbolic TypeRef を置換し、`Symbols.impls[(具体型, guarantee, method)]` から実装を選びます。actual Ginger TypeRef と解決済み parameter TypeRef に従って call boundary widening を行い、Python 値から Int / Int64 や T を推測しません。generic 本体を invocation ごとに再型検査することもありません。

call expression 自体の型は置換済み return TypeRef です。外側の expected type はその後の compatibility 検査にのみ使います。

| 呼び出しと格納先 | call の型・実装・effect |
|---|---|
| `var x: Float = add<Int>(1,2)` | call は Int / core.int.add / IntegerOverflow。格納境界で Float に変換 |
| `var x: Float = add<Float>(1,2.0)` | call は Float / core.float.add / FloatOverflow。第一引数を Float に変換 |
| `var x: Int = add<Float>(1,2.0)` | call は Float。Float → Int は拒否 |
| `var x: Int64 = identity<Int>(1)` | identity call は Int。格納境界で Int64 に変換 |

`print<Int>(add<Int>(1,2))` は `3`（未処理 IntegerOverflow 警告あり）、`print<Float>(add<Float>(1,2.0))` は `3.0`（未処理 FloatOverflow 警告あり）を出力します。Float 演算の引数式自体が failure を持つ場合は、その effect は従来どおり合算します。

generic 関数フレームは call site で解決した binding を保持し、本体の symbolic TypeRef を置換します。本体内では sig に明示した guarantee を能力証明として使います。Thunk の環境スナップショットは作成元の retained frame ID を保持し、関数終了後の force でも元 frame の型 binding を参照できます。sig / func の厳密な構造照合、型変数名の一致条件は変更しません。

関数本体では型注釈付きの `let name: Type = expr` / `var name: Type = expr` と再代入を使用できます。`let` と parameter は再代入不可、`var` は再代入可能です。宣言型は固定し、トップレベルと同じ安全な `Int → Float` / `Int → Int64` widening を初期化・再代入の境界で適用します。逆方向や `Int64 → Float` は許可しません。型注釈省略の `let x = 1` / `var x = 1` は未対応です。

関数本体全体がひとつのローカルスコープです。引数とローカル変数は同じ名前空間に属し、引数名や宣言済みローカル名の再宣言は禁止します。宣言は順番に処理し、型検査では initializer の検査後に binding を追加します。実行時は initializer が正常値を生成すれば Cell、宣言済み failure により NoValue になれば UninitializedBinding を追加します。宣言前参照や `var x: Int = x` は拒否します。呼び出しごとにローカル環境を作り、関数外や次の呼び出しへ binding は漏れません。

同名のグローバル変数をローカル変数で shadow できますが、グローバル binding 自体は変更しません。既存の名前解決に従い、関数からのグローバル変数の読み取り・代入は型検査で拒否します。そのため同名グローバルがあっても `var x: Int = x` は拒否します。nested block scope・nested function・一般的な closure は追加していません。

ローカル宣言では initializer の型を決定した後、宣言型との compatibility を検査します。次の例は overflow による初期化失敗後、`return y` で未初期化値を要求するため EvalError で停止し、トップレベルの resolve には到達しません。initializer / assignment の failure は既存の関数 failure 上限検査へ合算します。initializer が宣言済み failure で失敗した変数は値を持たない未初期化 binding とし、再代入が失敗した場合は以前の値を維持します。

```ginger
sig increment(Int) -> Int {
    failure { IntegerOverflow }
}
func increment(x: Int) {
    var y: Int = add<Int>(x, 1)
    return y
}
var result: Int = increment(9007199254740991)
resolve result {
    IntegerOverflow {
        result = 999
    }
}
print<Int>(result)
```

`failure { Never }` に置き換えると IntegerOverflow の上限違反です。`return add<Int>(x,1)` に宣言戻り値型を渡す推論は行いません。型変数は指定された型引数に束縛します。ローカルにも `Thunk<DeferredInt>` などを保存でき、latent failure・force・作成時の環境スナップショットは既存の Thunk 規則を維持します。

## 名前解決と名前の衝突

Ginger はすべての識別子を単一の名前表から検索しません。構文上の文脈で参照する宣言の種類が決まります。ただし、すべての宣言種類の名前空間が完全に独立しているわけではありません。内部の検索表が別であることと、宣言名の重複を許可することは同義ではありません。

| 同じ名前を使う組み合わせ | 現行規則 |
| --- | --- |
| 関数 × Guarantee / TypeGroup / FailureSet | 同名可能 |
| Guarantee × FailureSet | 同名可能 |
| TypeGroup × FailureSet | 同名可能 |
| 具体型 × TypeGroup | 同名禁止（標準 catalog を含む） |
| Guarantee × TypeGroup | 同名禁止（標準 catalog を含む） |
| FailureSet × FailureId / Never | 同名禁止 |
| 関数 × 変数 / 仮引数 / 具体型名 | 同名可能 |
| 別 Guarantee 間のメソッド | 同名可能。ただし継承したメソッドの再宣言は禁止 |
| 同一 Guarantee 内のメソッド | 同名禁止（引数数・型・戻り値が異なっても禁止） |

同種の `sig`、`func`、Guarantee、TypeGroup、FailureSet の同名重複は拒否します。catalog の宣言も検査対象です。`sig` と `func` の同名利用は一つの関数の宣言と本体の対応であり、オーバーロードではありません。同名 `sig` は `func` より先に必要です。位置ごとの引数型などの照合条件は「関数の宣言と実装」を参照してください。

### 参照する文脈

| 構文 | 参照対象 |
| --- | --- |
| `Shared(...)` | 関数の `sig` と、その実装（下記 dispatch 規則） |
| 裸の `Shared` | 現在のスコープの変数・仮引数などの binding |
| `require T guarantees Shared` | Guarantee |
| `require T in Shared` | TypeGroup |
| `failure { Shared }` | 個別 FailureId または FailureSet の展開 |
| `failure { IOErr when T in Shared }` | 条件の `Shared` は TypeGroup |
| `resolve` の handler 名 | 個別 FailureId のみ。FailureSet 名や Never は不可 |
| 型注釈の `Int` など | 登録済みの具体型 |

Guarantee を TypeGroup として、また TypeGroup を Guarantee として参照することはできません。TypeGroup 所属は Guarantee の能力証明になりません。FailureSet と FailureId は正規の宣言経路で同名にできないため、両方に一致した場合の優先順位は言語仕様として定義しません。

例えば次は有効です。

```ginger
guarantee Shared { witness(self: Self) -> Self }
failureset Shared { IOErr }
sig Shared() -> Unit { failure { Shared } }
func Shared() {}
Shared()
```

三つの宣言は共存し、failure 宣言だけが `{IOErr}` に展開され、`Shared()` はユーザー関数を呼び出します。runtime の関数フレームも宣言契約 `{IOErr}` を保持します。空の本体から IOErr イベントが発生するわけではありません。一方、静的には宣言された failure に対する `UNHANDLED_FAILURES` 警告が出ます。契約と実際のイベントは別です。

TypeGroup と FailureSet も同名で共存できます。例えば `typegroup Shared { Int }` と `failureset Shared { IOErr }` があるとき、`require T in Shared` は Int の所属を要求し、`failure { Shared }` は IOErr を宣言します。`failure { IOErr when T in Shared }` の条件も TypeGroup 所属で判定し、Int では IOErr、Float では空集合になります。

```ginger
sig Shared() -> Int {}
func Shared() { return 9 }
var Shared: Int = 4
print<Int>(Shared())
print<Int>(Shared)
```

これは `9`、`4` の順に出力します。同名の変数や仮引数は関数を隠さず、関数名も binding の読み取りを妨げません。binding がなければ裸の関数名は `unknown identifier` となり、関数名を第一級の値として参照できません。変数・仮引数のスコープと再宣言の制約は「関数の宣言と実装」の規則に従います。

### dispatch と宣言順序

通常の呼び出しは、まず `sig` に従って引数型・requirement を検査し、次の順で実装を選びます。

1. 同名のユーザー `func` があればその本体を呼び出します。同名 Guarantee メソッドや catalog の直接 builtin より優先しますが、sig の requirement は引き続き必要です。ただし標準の `eq`・`cmp`・`gt`・`lt` にはユーザー `func` 本体を定義できません。`balance` と `slope` にはこの制限はありません。
2. func がなければ、sig に直接指定された内部 builtin を使います。builtin の指定は catalog / 内部宣言用であり、公開ソースには書けません。
3. どちらもなければ、Guarantee requirement がちょうど1個ある sig で、その能力のメソッドへ dispatch します。通常は sig と同名のメソッドで、Self を射影した型契約も検証します。具体型では `(型 identity, Guarantee, メソッド)` の impl を選びます。既存の Ord 派生 API（balance / slope / gt / lt）は cmp の impl と結果の projection を使います。
4. generic 本体で型変数のままなら、明示された能力証明を確認して Guarantee / メソッドの選択を保持し、runtime の型 binding で impl を確定します。これは通常関数のオーバーロード探索ではありません。

実装を選べない呼び出しは拒否します。Guarantee のメソッド宣言だけでは通常の呼び出し用 sig は作られません。別 Guarantee に同名メソッドがあっても名前だけで横断検索しません。詳細は「guarantee と標準 catalog」を参照してください。`thunk` / `force` はこの通常 dispatch の例外です。

宣言は全体から収集されるため、呼び出しを宣言群より前に置けます。Guarantee・FailureSet・sig・func は、sig が func より先という制約の範囲で順序を変えても、Shared の解決・集合展開・呼び出し先・runtime 契約・実行結果は変わりません。無関係な宣言を間に挟んでも同じです。TypeGroup 所属も全宣言・register の収集後に確定します。これは変数の前方参照を許す規則ではありません。

### 具体型名と TypeGroup 名

具体型と TypeGroup に同じ名前を付けると宣言順にかかわらずエラーになります。標準型と標準 TypeGroup も対象です。関数 `Int` と型注釈 `Int` は共存できます。

初期メンバーと `register` はどちらも、型引数まで具体化した登録済みの型 identity を指定します。TypeGroup 自体をメンバーに指定することや、初期メンバーを同じグループへ再登録することはできません。

### thunk / force の intrinsic 名

`thunk` と `force` は専用の評価規則を持つ intrinsic です。標準の呼び出し構文 `thunk(expr)` / `force(t)` は使用できますが、通常関数として再定義することはできません。同名のユーザー定義 `func` は Symbol Builder の登録前に `cannot define func 'thunk': reserved intrinsic name` または `cannot define func 'force': reserved intrinsic name` で拒否され、関数本体の型検査には進みません。

禁止するのは `func` の名前だけであり、言語全体の予約語ではありません。同名の変数・仮引数・Guarantee メソッド・FailureSet など、独立した名前空間で従来許可されている識別子は使用できます。`thunkValue` や `enforce` も禁止しません。通常の変数参照と intrinsic 呼び出しは共存します。

```ginger
sig example(Int) -> Int {}
func example(force: Int) {
    return force(thunk(force))
}
print<Int>(example(8)) // 8
```

intrinsic 呼び出しは従来どおり通常の関数 dispatch より先に特殊評価されます。標準 catalog の `thunk` / `force` の sig は専用の型・effect 推論に必要なプレースホルダーとして維持し、同名 sig のソースからの再宣言は既存の `duplicate sig` 検査で拒否します。Thunk の型と潜在 failure 契約は専用規則で計算します。`thunk` は式を実行せず作成時の環境とともに保持し、`force` は保存環境で毎回再評価します（非 memoized）。failure 契約の検証・伝播・直接原因の保持と `resolve` の挙動は変わりません。

## 列挙ブロックの共通規則

`failureset`・`failure`・`typegroup`・`register` はカンマ区切りを使用し、原則として末尾カンマを許可します。単一要素ではカンマを省略できます。1行形式・複数行形式の両方を許可しますが、空白や改行だけでは複数要素を区切れません。

```ginger
failureset Calculation {
    DivideByZero,
    FloatOverflow,
}
sig calculate() -> Float {
    failure {
        DivideByZero,
        FloatOverflow,
    }
}
typegroup Number {
    Int,
    Float,
}
typegroup Mark {}
register Mark {
    Int,
    Float,
}
```

例外は `failure { Never }` です。Neverは単独・条件なし・末尾カンマなしでのみ宣言でき、`failure { Never, }` は禁止します。通常の `failure { DivideByZero, }` は有効です。

旧 `typegroup Name = ...` 形式（単一型・`|` による集合式の両方）と、カンマなしの複数要素列挙は廃止しました。互換処理はありません。`guarantee` のメソッド宣言、`resolve` 文・式のハンドラ、`func` の処理文には、このカンマ区切り規則を適用しません。

空ブロックの可否は既存規則を維持します。空のTypeGroupは許可し、空のfailureset・failure・registerは拒否します。

## guarantee と標準 catalog

Guarantee は `extends` で親を1つ指定できます。標準 catalog の `Ord extends Equatable` のように、子は親の能力を含みます。`require T guarantees Ord` を持つ generic 関数では、親のメソッドを使う `eq<T>(a,b)` も呼び出せます。継承したメソッドは、宣言元の Guarantee に登録された実装へ dispatch します。

子を実装する型には、親の実装も明示的に登録する必要があります。子の登録だけで親メソッドの実装は生成されません。子は新しいメソッドを宣言せずに親の能力を継承できますが、親もメソッドもない `guarantee Empty {}` は静的エラーです。複数継承は未対応です。

型分類には `typegroup Mark { Int, Float }` と `require T in Mark` を使います。`register` はTypeGroupへの所属追加だけを行い、操作能力を追加しません。`require T guarantees Addable` は操作能力の要求であり、TypeGroup所属で代用できません。`impl` は能力契約の実装・検証を担います。

TypeGroup の宣言は `typegroup Number { Int, Float }` のブロック形式に統一しました。`typegroup CustomTypes {}` は空集合です。`register Number { Int64 }` で明示的に拡張できます。全宣言と追加登録を収集して所属を確定し、同一 concrete type identity の重複は初期宣言との重複も含めて拒否します。guarantee と typegroup の同名宣言は標準catalogを含め禁止します。

標準TypeGroupも `register BoundedArithmetic { Float }` で拡張できます。この場合Floatのadd / sub / mulの静的契約にIntegerOverflowが加わりますが、演算能力・builtin dispatch・実際のfailure発生規則は変わりません。登録は処理対象プログラム内で完結します。

旧条件式 `when T guarantees Group` は拒否し、`when T in Group` への移行を案内します。通常の `require T guarantees Guarantee` は変更ありません。failureブロックはカンマ区切りで、Never単独宣言を除き末尾カンマを許可し、空ブロックやNeverとの混在は拒否します。静的契約は発生可能性を表し、resolveで回復するfailureも残します。runtimeイベントの発生記録と解決状態は別に管理します。

`register Mark { Int, Float }` は `typegroup Mark {}` に所属型を追加します。登録先はTypeGroupのみで、メソッドの有無を問わずguaranteeへのregisterは禁止です（`register target must be a typegroup: Mark is a guarantee`）。改行・末尾カンマ・前方参照を許可し、空ブロック・初期宣言を含む重複登録・TypeGroup名の要素指定は拒否します。未定義の登録先は `unknown register target` です。旧ソース構文 `register Int guarantees Mark` も拒否します。内部 JSON catalog の `registers` は既存フィールド名 `guarantee` を保持しますが、参照先にはTypeGroupを指定し、共通の検証経路でguaranteeへの登録を拒否します。

registerのTypeGroup専用化と空guarantee禁止にあたり、次の用途を調査しました。同じ名前でも各テスト・サンプルは独立したプログラムです。

| 宣言・参照箇所 | 分類と移行結果 |
| --- | --- |
| `catalog/math.json`: Addable / Subtractable / Multipliable / Negatable | 操作能力。各々 add / sub / mul / neg メソッドを持ち、既存implとsigのguarantees要件でdispatchする。register依存なし、変更なし。 |
| `catalog/ordering.json`: Equatable、Ord、`catalog/io.json`: Printable | 操作能力。eq / cmp / print メソッドと既存impl・sig要件を維持。標準catalog全体に空guarantee・registerによる能力登録なし。 |
| README、`test_register_blocks.py`・`test_enumeration_blocks.py`: Mark | 型分類。TypeGroup宣言、register、`require T in Mark`へ移行。Int / Float / Int64等の所属と重複検査を維持。 |
| `test_parameterized_type_identity.py`・`test_concrete_identity_positions.py`: Marker | 型分類。TypeGroupへ移行。Box・Pair・Thunkの完全な型identity、所属の分離、Thunk は契約名を含めて照合。 |
| `test_requirement_typevars.py`・`test_requirement_references.py`: registerを伴うG | 型分類。IntまたはFloatの集合とrequireをTypeGroupへ移行。操作・builtin dispatchとの結び付きなし。 |
| `scripts/Scene_33,34,81,83,84,153,156.ginger`: Mark / G | 型分類。公開名・全register要素を保持してTypeGroupへ移行。対応するrequireと所属拒否の期待診断も更新。 |
| `test_guarantee_method_arity.py`・`Scene_92.ginger`: H | 分類Cの検査用契約。複数guarantee要件でdispatchしない検査を維持するため、witnessメソッドとcore.int.negによる対応implを追加。 |
| requirement / guarantee method検査のG・A・B・H、failure / namespace検査のG・Shared・Example・BoundedArithmetic・Marker | 分類Cのfixture。witness(self: Self) -> Selfを追加し、推論・未実装契約の拒否・名前空間・同名method不在の検査を維持。標準catalog・演算子との結び付きなし。ローカル宣言禁止テストの空guaranteeは拒否例として維持。 |
| `Scene_50,74,75,76,79,80,151.ginger`: Shared / G / Mark | 分類C。上記の宣言・推論・未実装・impl位置検査を維持するwitnessメソッドを追加。 |

標準catalogのメソッド付き契約は分類Aとして維持しました。分類B（メソッドなし・有効な能力要件あり）は現行仕様に存在しません。残存する分類Cは検査用のみで、今回新たなTypeGroup移行はありません。既存TypeGroupの所属・registerによる拡張・可視範囲は変更していません。

標準の型分類 `BoundedArithmetic` / `FiniteArithmetic` はすでにTypeGroupです。所属は条件付きfailureの具体化に使われ、演算能力を生成しません。parser / ASTのブロック展開、宣言収集、typecheckの能力検査、lowerの演算子変換、evalのdispatch、failure契約比較とruntimeは維持します。分類用の旧guarantee登録は有効例から除去し、拒否テストだけに残します。未登録の具体型名や型変数・Selfなどの非具体identityは拒否します。

`guarantee` method は capability method の型契約の canonical source、`sig` は public generic call surface と public failure/effect contract を定義します。guarantee 経由で dispatch する sig は、method の `Self` を require が指定する型変数へ再帰的に projection し、引数数・引数型・戻り値型を照合します。Thunk の潜在契約も正規化後に一致する必要があり、widening では代用しません。この照合は、func / 直接 builtin を持たず、guarantee requirement が1個で同名 method に対応する sig が対象です。

`impl` は concrete type identity・保証・メソッドから builtin への対応を登録します。保証の存在、必要メソッドの存在、builtin 名の存在などを検査しますが、処理の意味や Python builtin の実際の型契約までは検証していません。

requirement の対象は sig に明示した型パラメータです。`sig make<T>() -> T { require T guarantees G }` のような戻り値だけの型パラメータも宣言できます。呼び出しでは `make<Int>()` の型引数について要件を検証します。

`require T guarantees G` は、call-site で具体型の保証登録を検査するとともに、generic func 本体で T に使用できる能力を明示します。本体の検査は、その関数の `require` 宣言を参照します。T の具体型が未知でも G のメソッドを使用できますが、require のない操作は拒否します。本体から require を自動推論しません。`require T in Group` は typegroup への所属制約で、guarantee の能力制約とは別です。両方を同じ T に指定できます。呼び出し元が宣言した所属条件は、本体から同じ型変数を明示型引数として渡す際、同じ typegroup の要求を満たします。

```ginger
sig addTwo<T>(T, T) -> T {
    require T guarantees Addable
    failure {
        StringOverflow when T in BoundedString,
        IntegerOverflow when T in BoundedArithmetic,
        FloatOverflow when T in FiniteArithmetic
    }
}
func addTwo(a: T, b: T) {
    return (a + b)
}
print<Int>(addTwo<Int>(1, 2))
print<Float>(addTwo<Float>(1.0, 2.0))
```

この例は `3` と `3.0` を出力し、Int の call には IntegerOverflow、Float の call には FloatOverflow の未処理警告が出ます。`return add<T>(a,b)` に置き換えても同じです。`(a + b)` は lower で同じ `add` call に変換されるため、型推論・能力検査・symbolic effect・failure の具体化・runtime dispatch・resolve 資格が一致します。既存の `-` / `*` と sub / mul、`(-a)` と neg も同じ方針です。require を削除すると explicit / infix の両方を定義時に拒否し、`addTwo<Int64>(1i64,2i64)` は call-site で Addable 不足を拒否します。

能力証明は Addable 専用ではありません。例えば `sig negate<T>(T) -> T { require T guarantees Negatable }` と `func negate(x: T) { return (-x) }` も有効です。操作能力の実装には既存の `impl` を使用し、要求メソッドと型契約を検証します。内部implは従来どおり要求メソッドの充足を検証し、guaranteeへのregisterも引き続き禁止します。TypeGroup所属は能力証明になりません。

`ginger/catalog/` の `math`・`cast`・`ordering`・`io`・`lazy` は `core/prelude.py` から自動で読み込みます。JSON の宣言は AST に変換され、ソースの宣言とともにシンボルを構築します。

catalog の `failures` は従来の文字列と条件付き object を混在できます。object は以下の形式だけを許可します。標準所属は `"typegroups": [{"name": "FiniteArithmetic", "members": ["Float"]}, {"name": "BoundedArithmetic", "members": ["Int"]}, {"name": "BoundedString", "members": ["String"]}]` と記述します。

```json
{
  "failures": [
    "DivideByZero",
    {
      "failure": "IntegerOverflow",
      "when": {"typevar": "T", "in": "BoundedArithmetic"}
    },
    {
      "failure": "FloatOverflow",
      "when": {"typevar": "T", "in": "FiniteArithmetic"}
    }
  ]
}
```

実行時は `thunk` / `force` を特別扱いし、通常の呼び出しは同名の `func`、sig 直結の builtin、guarantee 経由の impl の順に処理します。最後の経路は保証1個に対応する解決済み型変数から選んだ実装を使います。先頭引数の元の型や Python 実行時型からは選びません。

現在は単一ソースに宣言と実行文を記述できます。`Catalog.ginger`・`Code.ginger`・`Impl.ginger` を役割別に自動読み込みする仕組みはありません。Catalog とソースの責務や標準実装の置換は未確定です。

## failure と binding の解決

現在採用している仕様では、sig に宣言する failure は、呼び出し側が考慮すべき意味のある失敗可能性を記録する契約であり、その関数から外部へ漏れ得る failure の上限です。具体的な契約では、静的に推論した本体の `inferred_failures` が宣言の `declared_failures` の部分集合でなければなりません。generic 本体の条件付き契約には、下記の限定的な包含規則を適用します。

```text
inferred_failures ⊆ declared_failures
```

宣言に、現行実装では実際に発生しない failure が含まれていても許可します。resolveで回復可能なfailureも静的契約に含めます。実装バグや型検査で防ぐべき問題まで failure として列挙する必要はありません。

sig 本体に `failure { DivideByZero, FloatOverflow, FloatUnderflow }` のようなカンマ区切りのブロックを記述できます。1行・複数行と末尾カンマを許可し、空ブロックは拒否します。単独指定も `failure { Never }` のようにブロックが必要です。複数ブロックも許可し、重複・矛盾はブロックをまたいで検査します。`when` は各要素に個別に作用し、ブロック全体には指定できません。個別 FailureId は `core/failure_spec.py` に定義されたものに限られ、宣言済み failureset 名も使用できます。

- failure の省略と `failure { Never }` は、空集合、つまり「外部へ公開する failure なし」を表します。
- Never と通常 failure の混在は、記述順によらず拒否します。
- 同一 failure の重複（Never の重複を含む）は拒否します。
- failure 名に型引数は付けられません。
- JSON catalog とソースで、Never と重複の扱いを揃えています。

条件付き宣言の構文は `failure { <FailureId> when <TypeVariable> in <TypeGroup> }` です。条件の型変数はその sig の有効な型変数、typegroup は宣言済みである必要があります。条件は require とは独立した optional property なので、`when T in BoundedArithmetic` のために `require T in BoundedArithmetic` を追加する必要はありません。

内部の `FailureContract` は無条件の FailureSet と、`ConditionalFailure(FailureId, 型変数, guarantee)` の集合を保持します。generic 本体では条件を保存し、nested generic call は通常の型 binding で条件内の変数も置換します。

```ginger
sig relay<U>(U, U) -> U {
    require U guarantees Addable
    failure {
        StringOverflow when U in BoundedString,
        IntegerOverflow when U in BoundedArithmetic,
        FloatOverflow when U in FiniteArithmetic
    }
}
func relay(a: U, b: U) {
    return addTwo<U>(a, b)
}
```

先の addTwo と組み合わせると、callee の `T in BoundedArithmetic` は caller の `U in BoundedArithmetic` に置換されます。FiniteArithmetic の条件も同じく T から U に置換します。具体型が決まった call-site では TypeGroup の所属を評価し、`relay<Int>(1,2)` は `{IntegerOverflow}`、`relay<Float>(1.0,2.0)` は `{FloatOverflow}` に具体化します。この集合を effect・未処理警告・resolve 資格・user function の runtime 契約・`CallFrame.declared_failure_contract` に使います。CallFrame に symbolic contract は保持しません。

上限検査では、FailureId・型変数・guarantee の3要素が完全一致する条件だけを同一視します。無条件の `failure { IntegerOverflow }` は同じ failure の conditional effect を cover できます。逆に、無条件で推論された IntegerOverflow を conditional declaration だけで cover することはできません。`failure { Never }` は conditional effect も cover しません。余分な無条件 failure を宣言する既存コードは有効で、Float の call にもその公開契約を残します。

```ginger
var integer: Int = addTwo<Int>(9007199254740991, 1)
resolve integer {
    IntegerOverflow {
        integer = 0
    }
}
var floating: Float = addTwo<Float>(1.0, 2.0)
```

integer の resolve は許可され、実際の overflow を回復できます。floating の initializer は IntegerOverflow を持たないため、floating に対する同じ handler は静的エラーです。floating は FloatOverflow を持つので、その handler は許可されます。`thunk(addTwo<T>(...))` の潜在契約も concrete binding で既存の FailureSet に具体化し、runtime ThunkValue に symbolic contract は追加しません。

conditional Never、集合参照自体への `when` 条件、同一 conditional clause の重複、同じ failure の unconditional / conditional の併記は拒否します。型名比較・AND / OR・任意の boolean・runtime 値条件・failure 型変数は未対応です。guarantee inheritance、associated types、overload、advanced typeclass resolution も導入していません。

通常ユーザー関数では、到達可能なローカル宣言の initializer、再代入の右辺、return 式、式文の failure を合算し、未宣言 failure の伝播を型検査で拒否します。通常の呼び出しは callee の sig と引数式の failure を合算します。標準 add / sub / mul は上記の conditional contract を置換して使用します。条件付き宣言に表現されていない実装由来 failure も、該当 guarantee / method の実装から保守的に合算します。最初の無条件 return より後は failure 集計から除外しますが、既存の型検査は続けます。関数内 resolve で回復する failure も合算に残します。handled による上限検証の保留は廃止しました。

標準 `div` は `DivideByZero`・`FloatOverflow`・`FloatUnderflow` を無条件に宣言しています。`div(1.0,2.0)` も3つすべてを持ちます。トップレベルで処理対象にしなければ未処理警告が出ます。値に応じた failure の絞り込みは行わないため、除数がゼロでない呼び出しも警告対象です。

```ginger
var x: Float = div(1.0, 0.0)
resolve x {
    DivideByZero {
        x = 0
    }
    FloatOverflow {
        x = 0
    }
    FloatUnderflow {
        x = 0
    }
}
print<Float>(x)
```

この例は警告なしで `0.0` を出力します。initializer が値を生成できないと、x は型・可変性・原因 event ID を持つ `UninitializedBinding` になります。`resolve x` はその原因 `FailureEvent` の FailureId に一致する handler を実行し、handler 内で x への write が成功した場合だけ元 event を resolved にします。

resolve の静的資格は対象 binding に対する最新の write（initializer または assignment）から宣言・推論した failure 集合で検査します。通常の再代入はこの集合を置き換え、他 binding への write や式文は変更しません。handler は条件付き実行なので、後続 resolve では未実行経路と各 handler の最後の write の集合を合算します。同一 resolve 内の重複 FailureId、未知名、Never、failureset 名は拒否します。最新 write の failure 集合が空でなければ、集合外の FailureId も拒否します。対象は宣言済みの var に限ります。最新 write の failure 集合が空の場合は、既知の個別 FailureId を指定できます。宣言と各ハンドラの型は検査しますが、この経路は実行されず、failure 契約や未処理警告にも加算されません。

- `resolve x` は、変数 x の最新の失敗に対応するハンドラを一つだけ実行します。ブロックの先頭に共通の `let`・`var` 宣言を書けます。共通変数はすべてのハンドラから参照でき、各ハンドラ自身の宣言は兄弟ハンドラには見えません。いずれも resolve 文の外には出ません。同名の再宣言は禁止です。
- ハンドラは外部変数を参照でき、外部変数への直接代入は回復対象の x に限ります。共通またはハンドラ固有の var は再代入でき、let は再代入できません。ハンドラ内の resolve 文でローカル var の failure を明示的に回復できます。ネストしても外側の書き込み制限が適用されます。文のハンドラ内の return は禁止です。
- x に未解決の直接原因があり、その種類に対応するハンドラがある場合だけ、共通宣言を記述順に初期化してから選択済みのハンドラを実行します。初期化時の failure は独立したイベントとして記録され、`caused_by` は x の元イベントを指します。ハンドラの再選択は行いません。失敗した変数の読み出しには通常の未初期化規則が適用されます。
- latest write が success なら no-op です。過去の正常値が残っていても latest write が failed なら handler を実行できます。他の unresolved event を検索しません。原因 FailureId に一致する handler がない場合も何もしません。
- handler が `print<Int>(1)` などを正常に終えても、target への write が成功しなければ元 event は unresolved のままです。過去の正常値は保持され、その値を読む処理も継続できます。成功値が一度もなければ UninitializedBinding のままで、後続 read は fatal です。
- handler の target への代入が新しい宣言済み failure で失敗し、回復できなければ元 event と新 event は両方 unresolved です。既存値は保持し、新しい失敗代入が latest write になります。新 event の `caused_by` は元 event ID になります。元 event を handler の実行だけで resolved にはしません。
- 成功時も event を削除せず、`ExecutionResult.failure_history` に resolved として保持します。`unresolved_events` は status に基づいて除外します。
- FailureContractViolation、EvalError、Python 内部例外は resolve の対象外で、従来どおり fatal です。

トップレベル未処理警告は write statement ごとに保持し、後続 resolve は最新 write の handler 対象だけを covered とします。同じ FailureId を持つ古い write の警告は消しません。handler 内の式や代入の failure は別の statement として集計し、後続 resolve はその handler の最新 write も対象にできます。静的な coverage は runtime 回復の成功を保証しません。警告だけでは実行を止めず、関数本体の上限契約違反を型エラーにする規則は維持します。

builtin の宣言は静的解析が信頼する契約です。Python実装から契約を自動推論しませんが、runtimeでは実際のRaisedFailureを宣言と照合します。独自 builtin sig の宣言漏れは静的には検出できませんが、実際に未宣言 RaisedFailure が出た境界で契約違反として検出します。print / IO の failure 契約は未確定です。有効な Int の toFloat は failure を持ちません。現在、標準 print の出力失敗や、低水準 Python API から不正な巨大整数を直接渡した場合の toFloat 変換失敗は Python 例外として伝播し、通常の `FailureEvent` には変換されません。

旧 `try` / `catch` 構文は削除しました。予約語として保持し、使用すると `try/catch has been removed; use resolve <binding>` という構文エラーになります。失敗し得る式の結果を var の initializer または再代入に置き、resolve でその binding を回復してください。

## 属性構文の廃止

Ginger の属性構文はすべて廃止しました。`@attr.io`、`@attr.handled` および汎用の `@attr.<name>` 構文は使用できず、通常の構文エラーになります。IO 操作に属性宣言は不要です。旧コードは属性を削除し、failure の扱いは通常の failure 契約と必要に応じた binding の resolve で記述してください。Catalog JSON の sig に `attrs` キーがある場合も、空配列を含め明示的に拒否します。

failure の種類を指定しない runtime の握りつぶし、呼び出し先の静的 failure の除去、自身・直接依存・間接依存を理由とする上限契約検証の保留は行いません。`FAILURE_CONTRACT_DEFERRED` の note も生成しません。builtin の宣言を信頼する既存の検証境界は引き続き存在します。

旧仕様では Phase 1 で `@attr.handled` を廃止した後も、宣言メタデータとして `@attr.io` と汎用属性構文を維持していました。現在はそれらも廃止し、AST・属性レジストリ・属性検証から撤去しています。

Phase 1 時点では failure 履歴や statement 単位の継続は未導入で、未処理の `RaisedFailure` は例外として伝播して実行を停止していました。`@attr.handled` の廃止と、以下の runtime 導入は別の段階で行いました。`@suppress` は導入していません。

## 内部 runtime の骨格（Phase 2）

`ginger/runtime/failures.py` に `FailureEvent` / `FailureStatus`、`context.py` に `RuntimeContext` / `CallFrame`、`results.py` に `Value` / `NoValue` / `EvalResult` / `ExecutionResult` を追加しました。具体的な静的契約と runtime 境界契約は FailureId の集合、generic 本体の静的契約は無条件集合と conditional clause、実行時履歴は発生ごとに異なる event ID を持つ記録として分離します。

RuntimeContext 内で event / call ID を採番します。イベントとフレームは不変のスナップショットで、context の操作が同じ ID の記録を更新します。更新後の状態は context から再取得します。resolved にしても履歴から削除しません。pending はイベント ID の参照です。Phase 2 時点では関数境界の自動伝播は未実装でしたが、現在は終了時に unresolved な参照だけを親 frame へ伝播します。

`Value(None)` は正常な Unit、`NoValue()` は値の欠落です。ExecutionResult は環境の対応表と履歴のスナップショットを保持しますが、環境内の値そのものを深くコピーしません。未解決イベントは保持した履歴から取得します。

Phase 2 時点では単体で使用できる内部構造のみを導入しました。Phase 3 の接続範囲は以下のとおりです。

## builtin failure bridge（Phase 3）

`ginger/runtime/builtin_bridge.py` を実際の builtin 呼び出し境界へ接続しました。正常終了は `EvalResult(Value(v))`、builtin 自身の宣言済み `RaisedFailure` はイベント登録と `EvalResult(NoValue(), related_event_ids)` に変換します。runtime は具体化済みの sig 契約と標準整数演算の実装別契約を `builtin_failure_contract` で検証します。静的解析では caller-visible な conditional contract を使用し、そこに表現されていない実装由来 failure の保守的な合算に同じ helper を使用します。独自の直接 builtin sig は自身の宣言を使用し、実装名だけで契約を補いません。

引数評価は bridge の外で先に行い、引数の failure を外側 builtin の契約で判定・再登録しません。origin は `core.int.add` などの実装 ID です。実行ごとに内部 RuntimeContext と `<program>` の root call を作り、ユーザー関数内の builtin にも暫定的に同じ root call ID を使用します。これは Phase 3 時点の制限で、Phase 5 で関数別 CallFrame を導入しました。

Phase 3 時点では互換境界 `legacy_value` が NoValue を RaisedFailure へ戻し、既存停止挙動を維持していました。この互換境界は Phase 4 で撤去しました。

Phase 3 時点の未宣言 RaisedFailure の再送出は、Phase 7 で FailureContractViolation に置き換えました。通常イベントとしては登録しません。Python の実装エラーはイベント化しません。標準Float除算自身がゼロ除算をRaisedFailureとして通知します。bridgeはPython内部例外を変換しません。内部テストでは `_eval_program_with_context` に context を渡して通常と同じ経路を観測できます。Phase 8 で pipeline から ExecutionResult と履歴を公開しました。

## statement 単位の継続（Phase 4）

宣言済み builtin failure は `FailureEvent + NoValue` として式の親へ返します。引数は左から右に評価します。builtin・guarantee 経由の演算では、NoValue に達したら残りの引数と呼び出し先を実行しません。ユーザー定義関数では後続引数も評価し、失敗した引数を具体化済みの仮引数型・原因 event ID を持つ `UninitializedBinding` として束縛して、本体を実行します。未使用なら正常に戻れますが、読み出すと既存の `EvalError` で停止します。引数評価中の失敗済み変数の読み出しも致命的停止のままです。正常値の型検証・generic の静的型検査は維持し、未使用引数のイベントも未解決記録に残します。値を必要とする builtin は NoValue を伝播し、文を未完遂にして次の独立した文へ進みます。実行済みの副作用は取り消しません。

```ginger
print<Float>(div(1.0, 0.0))
print<Int>(3)
```

この例は静的警告に続いて `3` を出力します。最初の print は呼び出されず、DivideByZero のイベントは unresolved のまま残ります。同じ failure の再発は別イベントです。`RuntimeContext.incomplete_statements` で root call ID、scope、文の index / 種類、原因 event ID を内部的に確認できます。index は program items または関数 body 内の0始まりで、source locationではありません。

初期化失敗には `UninitializedBinding` を使用します。型・可変性・原因 event ID のみを保持し、None・0・NoValue を変数の値として保存しません。初期化 failure 自体では停止せず、独立した statement の実行を継続します。ただし後続処理が未初期化 binding の値を要求すると、識別子の読み出し境界で fatal な `EvalError` により runtime を停止します。未宣言変数とは区別した診断に binding 名と原因 event ID を含めます。未初期化状態を NoValue として依存先へ伝播せず、新しい binding も FailureEvent も作成しません。元イベントの履歴・status と未初期化 binding は停止時点まで保持します。この停止は resolve の対象でも FailureContractViolation でもありません。未初期化 var は後の正常代入で回復できます。再代入失敗も原因 event ID を保持する `UninitializedBinding` に置き換え、以前の正常値は読み出せません。トップレベル・関数ローカルとも、旧値を読み出さない正常な再代入で回復できます。通常の再代入で回復しても、過去の未解決 failure イベントは解決・削除しません。未宣言変数・型エラー・未宣言 RaisedFailure・Python 内部例外などの致命的エラーでは継続しません。

関数本体の通常文でもNoValueなら次の独立文へ継続します。Phase 5以降は関数ごとのpendingを保持し、正常値・正常Unitと未解決failureが共存できます。明示returnなしで本体末尾へ到達した場合は、途中に未完遂文があっても正常Unitです。return式がNoValueなら関数を終了し、caller側で継続します。

現在の resolve は対象 binding の latest failed write の直接原因だけを扱います。handler が実行されたこと自体では resolved にせず、handler 内で target への write が成功した場合に status を更新します。

Thunk / force は EvalResult の受け渡しに必要な対応のみ行い、遅延評価・snapshot の既存規則は維持します。潜在契約のruntime照合は Phase 9 で追加しました。Phase 4 時点の公開 API は環境辞書でした。Phase 7 で契約違反、Phase 8 で ExecutionResult と履歴公開・main診断を導入しました。正常終了・契約違反時は未初期化bindingも結果環境に保持します。未初期化値の読み出しによる EvalError は他の fatal EvalError と同様に例外として表面化し、ExecutionResult は返しません。内部入口へ渡した環境と RuntimeContext には停止までの状態が残ります。

## 関数呼び出しごとの pending 伝播（Phase 5）

実行開始時の `<program>` に加え、ユーザー関数を呼ぶたびに一意の CallFrame を作成します。parent_call_id は呼び出し元、declared_failure_contract は sig の契約を call-site binding で具体化した FailureSet です。type_bindings は解決済みの Ginger 型を保持します。実際に発生したイベントの pending_event_ids とは別に保持し、関数終了時の runtime 契約検証に使います。

RuntimeContext.current_call_id を scope で切り替え、正常終了・NoValue・fatal 例外のいずれでも親へ復元します。終了したframeの履歴は削除しません。builtinイベントは発生時のcurrent call IDと実装originを保持し、callee終了時は未解決イベントIDだけをcallerへ渡します。イベントは作り直さず、発生元call IDも変更しません。resolvedイベントは履歴に残し、親pendingには追加しません。EvalError や Python 内部例外による fatal 終了時も、それ以前に発生した未解決イベントの参照は親へ伝播します。ただし FailureContractViolation による終了時は pending の親への伝播を停止し、既存のイベント履歴は保持します。

CallFrame.pendingが実行時の正本です。関数のEvalResultには生成された値（またはNoValue）と関連イベントIDを添えます。正常値はpendingがあっても利用でき、値を得たことだけでfailureをresolvedにしません。関数末尾への到達は正常Unit `Value(None)` であり、途中の未完遂文によるpendingがあってもNoValueにはしません。失敗したreturnはPhase 4同様、関数を終了してNoValueを返します。callerはその依存文を未完遂とし、独立した次の文へ進みます。

incomplete statementには実際のユーザー関数call IDが記録されます。resolve の選択根拠は RuntimeContext の latest write metadata が保持する直接の原因 event ID であり、関数の pending 全体を処理しません。

同関数の反復呼び出し・再帰も呼び出し単位で区別します。テストの再帰は条件分岐のない現構文に合わせ、host builtinが3回目でfatalエラーを出す有限の実行でframe分離とcleanupを検証しています。FailureContractViolation導入はPhase 7、公開ExecutionResultはPhase 8、returnの終了規則とThunk契約の統合はPhase 9で確定しました。

## function local resolve

`resolve <binding>` は top-level var と、同じ関数内で宣言済みの local var に使えます。
let・parameter・未宣言 binding は対象にできず、関数から global binding を操作することもできません。
文の handler 内の return は禁止です。ローカル var の明示的な回復には nested resolve 文を使用できます。

```ginger
sig safeAddOne(Int) -> Int {
    failure { Never }
}
func safeAddOne(x: Int) {
    var result: Int = add<Int>(x, 1)
    resolve result {
        IntegerOverflow {
            result = 888
        }
    }
    return result
}
```

`safeAddOne(1)` は 2、`safeAddOne(9007199254740991)` は 888 です。
内部で IntegerOverflow が起こり得ても、関数境界までに確実に回復するため `failure { Never }` にできます。
local resolve は既存の BindingWrite と `(call ID, binding name)` を使い、top-level と同じ evaluator を通ります。
初期化失敗・再代入失敗はともに UninitializedBinding を保存し、resolve は最新 write の直接原因 event だけを回復します。
反復呼び出し・caller/callee の同名 local は独立します。

関数の outward contract は各 statement の failure 履歴を合算し、確実に回復する最新 write の
matching FailureId だけを除去します。handler の最後の target write が failure-free と証明できることが必要です。
handler が存在するだけ、print だけ、target write が失敗し得る場合は元 failure が残ります。
handler 自身が生む failure、古い write の failure、無関係な pending event も残ります。
conditional failure は既存の条件節を保持し、回復する FailureId の節だけを除去します。
複数 handler 後に合流した write 履歴や、正常値と pending が共存し得る複数文の callee・由来不明の Thunk は
保守的に契約へ残します。top-level の既存 warning coverage は変更していません。

`tests/test_local_resolve.py` に local recovery・契約・call isolation・direct cause・Thunk・generic の回帰テストがあります。
Scene 174 は initializer と Never、175 は再代入失敗後の回復、176 は最新 event のみの回復、177 は反復 call isolation を確認します。

## binding に基づく resolve runtime

`resolve <binding>` が対象とするのは current value ではなく **latest write attempt** です。initializer と assignment を同じ write として扱います。

```ginger
var x: Float = 5.0
x = div(1.0, 0.0)
resolve x {
    DivideByZero {
        x = 0
    }
}
print<Float>(x)
```

出力は `0.0` です（静的には未指定の FloatOverflow / FloatUnderflow の警告が残ります）。失敗した再代入の直後は UninitializedBinding、latest write は failed です。独立した文は継続できますが、x の読み出しは停止します。handler の正常代入で current value は 0.0、latest write は success になり、元の DivideByZero event だけが resolved になります。

```text
initializer / assignment が NoValue
→ 原因 event ID を保持する UninitializedBinding に更新
→ latest write に直接原因 event ID を記録
→ resolve binding が matching handler を実行
→ handler 内の target write 成功で元 event を resolved に更新
```

metadata は RuntimeContext の `(call ID, binding name)` ごとの不変な BindingWrite レコードに保持します。Cell は frozen のままで、ThunkValue / ThunkHandle は変更しません。成功 write は原因 ID を空にし、成功 write 数を増加させます。resolve はこの数の変化で新たな回復を判定するため、既存値だけで元 event を resolved にしません。handler 内で回復後に再び代入が失敗した場合は、元 event は resolved、新 event は unresolved、latest write は新しい失敗です。

`UninitializedBinding.related_event_ids` は診断用として維持します。値を要求する builtin の引数の NoValue は後続評価を止め、失敗した return は関数を終了するため、失敗 write の最新の関連 event ID が直接原因です。正常値と pending が共存した earlier event は回復しません。`calculate(mul<Float>(1e308, 1e308), 1)` では calculate 本体を実行します。失敗した仮引数を読むと致命的停止し、呼び出し元の resolve には到達しません。仮引数を使わず正常値を返した場合は successful write となり、その binding の resolve では引数由来の未解決イベントを回復しません。

`x = bad1()` の後に `x = bad2()` があれば、resolve x が見るのは bad2 の失敗だけです。同じ FailureId でも event ID で区別し、bad1 の event は unresolved history に残します。さらに `x = 123.0` が成功すれば latest write は success となり、古い失敗は回復対象になりません。その literal write に failure はないため、対応する handler は静的にも拒否されます。静的 failure がある write が runtime で成功した場合は、resolve は合法ですが no-op です。

handler の新 event には `caused_by = 元 event ID` を設定します。target への代入が失敗した場合も latest write はその新しい失敗で置き換え、元の write には戻しません。fatal な契約違反・EvalError・Python 例外は通常の終了経路へ変換しません。

Thunk value の作成成功後に `force(t)` が失敗しても t への write ではないため、`resolve t` の資格には潜在 failure を追加しません。`var result: Int = force(t)` や `result = force(t)` の失敗は result の write として回復できます。式形式の `resolve force(t) { ... }` でも代替値を生成できます。

手動確認用: Scene 170 は failed reassignment の回復、171 は最新の失敗だけの回復、172 は回復しない handler 後の読み出し停止、173 は calculate の引数失敗後、仮引数の読み出しで停止する例です。

resolved event も履歴に残ります。CallFrame.pending_event_ids の参照は伝播履歴として保持し、現在有効な pending は `RuntimeContext.unresolved_pending` が status を照合して取得します。callee 終了時も unresolved だけを caller へ渡します。ExecutionResult の公開フィールドは変更していません。

## Thunk と遅延評価

型注釈は `Thunk<SigTypeName>`、型パラメータがある場合は `Thunk<Deferred<Int>>` のように書きます。指定する名前は引数が0個の登録済み sigtype です。宣言は使用箇所の後にも置けます。戻り値の型と潜在 failure の上限はこの宣言で決まります。

```ginger
sigtype DeferredInt() -> Int {
    failure { IntegerOverflow }
}
var t: Thunk<DeferredInt> = thunk(add<Int>(9007199254740991, 1))
var x: Int = force(t)
resolve x {
    IntegerOverflow { x = 0 }
}
print<Int>(x)
```

この例は `0` を出力します。`thunk(expr)` は式と作成時の環境を保存し、`force(t)` のたびに式を評価します。作成だけでは内部式の failure は発生しません。同じ注釈で `thunk(1)` も保存できます。その場合も force の静的な上限には IntegerOverflow が含まれます。

変数には型注釈が必要です。既存の Thunk 値の代入や引数渡しでは契約名と型引数が一致する必要があります。異なる sigtype 間の暗黙変換はありません。型変数や条件付き failure が未具体化の契約は Thunk に適用できません。旧形式 `Thunk<Int><IntegerOverflow>` は廃止しました。

## 現在の制限・未確定事項

| 項目 | 制限・判断が必要な点 |
|---|---|
| 型変数の束縛 | 通常のgeneric呼び出しでは全型引数を宣言順に指定。演算子はオペランドから解決 |
| 型宣言・コンテナ | nominal type declarations、type aliases、Array は未実装 |
| 型引数・ジェネリクス | TypeRef の再帰照合・置換に対応。一般的な variance、failure 型変数、overload、alpha-equivalence は未対応 |
| guarantee の契約 | 明示した require を generic 本体の能力証明に使用。型・guarantee・method による既存 impl dispatch を維持し、単一継承に対応。複数継承・associated types・overload は未対応 |
| failure の契約 | 型変数のTypeGroup条件と、条件の一致による上限検証に対応。ジェネリックfailuresetに対応し、一般的な条件論理は未対応。builtin 実装の自動推論はなく、print / IO の契約は未確定。未処理は警告 |
| resolve | トップレベル／関数 local の var に対応。let・parameter、failureset handler、全種 failure を処理する handler、failure 値の取得構文は未対応 |
| handled | 廃止済み。sig / func / builtin sig で指定するとエラー |
| Thunk | 明示的な潜在failure上限契約を保持し、forceで復元する。本体上限契約を検証 |
| Catalog とソース | 役割の強制や複数ファイルの読み込みはない |
| 名前付き引数 | genericなユーザー定義関数で対応。値は記述順に評価し、funcの仮引数名へ束縛 |
| スコープ | 関数外変数への参照は通常の型検査で拒否。評価器には外側環境を参照する処理が残る |
| 関数内ローカル変数 | 型注釈付き let / var と var 再代入に対応。local resolve に対応。型注釈省略は未対応 |
| CLI | main がサンプル固定。入力パス指定の CLI は未実装 |
| String・制御構文など | String はリテラルと変数への格納・再代入に対応。条件分岐、ループ、ユーザー定義データ構造は未実装 |

未実装項目は、今後追加すべき必須機能を意味しません。対象に含めるかどうかも含め、別途判断が必要です。

## テスト

`tests/test_name_resolution_contracts.py` は公開ソース経路で同名宣言の共存、Shared の全12有効宣言順序・前方呼び出し・runtime契約、関数とbinding / 型名の区別、TypeGroup / FailureSet の文脈別解決、catalog builtin / Guarantee / generic dispatch、同種宣言の重複拒否を確認します。衝突・能力証明・resolve・メソッド重複の既存テストはそれぞれ `test_typegroup_contracts.py`、`test_requirement_references.py`、`test_generic_guarantees.py`、`test_failureset.py`、`test_guarantee_method_uniqueness.py` にあります。

`tests/test_parameterized_type_identity.py` は再帰的 identity・specialized dispatch・登録済み opaque 型・effect との分離、`tests/test_concrete_identity_positions.py` は登録位置の symbolic / Self 拒否と 明示的な型束縛を確認します。`tests/test_thunk_syntax.py` は新構文・旧構文拒否・Never、`tests/test_guarantee_method_signature.py` は Self projection と型契約の一致、`tests/test_requirement_typevars.py` は 明示した型パラメータへの requirement を確認します。

`tests/test_empty_guarantees.py` は空・コメントのみの定義、require / implからの前方参照、複数宣言、内部ASTとcatalogの拒否、および標準能力・ジェネリックfailuresetとThunkの維持を確認します。能力要件のみのguaranteeと、それに対する正当な空implは現行仕様に存在しないため、正常系を追加していません。

failure 契約の自動回帰テストは `tests/test_failure_contract.py` にあります。上限契約、宣言正規化、handled の拒否・Thunk / builtin の契約と、既存の型検査・サンプルの回帰確認を担います。`tests/test_generic_guarantees.py` は generic 本体の能力証明、explicit / lowered call の一致、deferred dispatch と frame binding を確認します。`tests/test_conditional_failures.py` は Int / Float の具体的 effect、nested substitution、resolve / Thunk、catalog と runtime 契約を確認します。`tests/test_float_underflow.py` は静的リテラル検証、正確なゼロ、正負の underflow、generic / Thunk / 関数内 resolve、外部 subnormal の受理とゼロ消失の検出を確認します。`tests/test_float_finite.py` は有限値と符号付きゼロの literal、正負の Float overflow、ゼロ除算優先順位、不正な外部入力、alias、resolve / Thunk を確認します。`tests/test_builtin_value_contract.py` は non-finite return の拒否と他型・opaque 型の回帰を確認します。`tests/test_resolve.py` は静的資格、no-op、原因 event の分離、回復条件、部分 resolve の警告、handler failure と caused_by、Thunk/force、旧構文拒否を確認します。履歴・契約違反・statement 継続の既存テストも resolve に移行しています。

```sh
python3 -B -m unittest discover -s tests -v
```

## プロジェクト構成

| 場所 | 役割 |
|---|---|
| `ginger/main.py` / `pipeline.py` | サンプルの起動と処理フロー |
| `ginger/tokenizer.py` / `parser.py` | 字句解析・構文解析 |
| `ginger/ast.py` / `lower.py` | AST・型参照の定義と演算子式の変換 |
| `ginger/symbols_builder.py` | 宣言の収集、sig / func の対応・catalog の検証 |
| `ginger/typecheck.py` | 型・制約・failure 契約と resolve 資格の静的検査、明示的な型束縛と演算子の型解決 |
| `ginger/eval.py` | 文・式の評価、binding 回復の確認、ユーザー関数と Thunk の評価境界 |
| `ginger/builtin.py` | Python の組み込み実装と静的解析・runtime 共通の builtin failure 契約 |
| `ginger/runtime/` | event / call frame 履歴・status・caused_by、契約検証、builtin bridge、評価結果・実行スナップショット、Thunk の保持データ |
| `ginger/catalog/` / `core/` | 標準 JSON 定義、読み込み、failure 定義 |
| `ginger/scripts/` | 現行の動作例と過去の試行サンプル |
| `tests/test_failure_contract.py` | failure 契約・検証境界・既存動作の自動回帰テスト |
| `tests/test_resolve.py` | binding に基づく resolve の静的検査・runtime・警告の回帰テスト |

## 開発上の注意

この README は現時点の実装状況の記録です。未確定事項はコードや README のどちらかを正と決めつけず、設計判断を先に行います。

古い `catalog` / `fn` / `args:` 構文、`run_ginger.py` による起動、Catalog / Code の自動分離は現行の使い方ではありません。`scripts/` の古いサンプルやコメントにも不一致があります。既存ファイルの存在だけを、対応機能や互換性の保証とは扱わないでください。

### failureset

既存の FailureId 集合に名前を付け、sig の failure 宣言で参照できます。

```ginger
failureset CalculationFailure {
    DivideByZero,
    FloatOverflow,
    FloatUnderflow,
    IOErr
}
sig calculate() -> Float {
    failure { CalculationFailure }
}
func calculate() {
    return div(1.0, 2.0)
}
```

symbols 構築時に名前を個別の FailureId 集合へ展開し、既存の failure
契約検証を適用します。通常の failure 宣言と併用でき、展開後の重なりは集合の和に
なります。同じ名前を sig に繰り返し記述する既存の重複エラーは維持します。
定義位置にかかわらず参照でき、catalog JSON の既存の `failures` 配列からも、
同じプログラム内の source failureset を参照できます。catalog 単独での解決には
その定義が必要です。failureset は既存の文字列 entry を維持し、conditional object の failure には指定できません。

要素は直接の既知 FailureId（ジェネリック定義では以下の条件付き指定も可）に限定します。未知の要素、要素の重複、`Never`、
集合名の重複、ネスト（自己参照を含む）はエラーです。空の定義は現段階では未対応として
拒否します。FailureId および `Never` と同名の集合は曖昧になるため禁止し、
guarantee・typegroup・関数とは同名を許容します。具体型名とも同名を許容します。文脈ごとの解決と衝突制約は「名前解決と名前の衝突」を参照してください。

型パラメータを1つ持つジェネリックfailuresetでは、TypeGroupによるfailure条件を名前付きで再利用できます。

```ginger
failureset AddFailures(T) {
    StringOverflow when T in BoundedString,
    IntegerOverflow when T in BoundedArithmetic,
    FloatOverflow when T in FiniteArithmetic,
    FloatUnderflow when T in FiniteArithmetic,
}
sig inner<U>(U,U) -> U {
    require U guarantees Addable
    failure { AddFailures(U) }
}
func inner(a: U,b: U) {
    return a + b
}
print<Int>(inner<Int>(1,2))     // 3
print<Float>(inner<Float>(1.0,2.0)) // 3.0
```

宣言は `failureset Name(T) { ... }`、参照は `Name(Type)` です。型パラメータ名には
既存の型変数規則（`T`、`U`など大文字1文字）を使用します。型変数が未確定なら
`when T in Group` を保持し、関数間の型具体化で対応する型変数へ置換します。
具体型が確定すると既存のTypeGroup所属判定を適用します。標準環境では
`AddFailures(Int)` は `IntegerOverflow`、`AddFailures(Float)` は
`FloatOverflow, FloatUnderflow` です。条件に一致しなければ空集合になります。
空の展開結果は許可しますが、`failure {}` や空のfailureset定義は許可しません。

`register BoundedArithmetic { Float }` を追加すると、`AddFailures(Float)` にも
`IntegerOverflow` が含まれます。宣言・登録の位置には依存しません。
Addableの操作能力とTypeGroup所属は独立し、登録によってbuiltinの実際のfailure発生規則は変わりません。

`failure { DivideByZero, AddFailures(U), }` のような混在や、Thunkの潜在failureとして
使用できます。`thunk()` の生成は遅延計算を実行せず、`force()` に潜在契約が適用されます。
上の例ではFloatの公開上限に `FloatUnderflow` も含めていますが、加算自体の既存契約は変更しません。
静的契約は発生可能性を記録し、resolveによる回復後も残ります。runtimeイベントの発生・解決状態とは
別であり、正常な計算でfailureイベントを生成することはありません。

引数なしfailuresetは従来どおり参照できます。ジェネリック集合の型引数省略、引数なし集合への型引数、
複数型引数、未定義集合・TypeGroup、スコープ外の型変数を拒否します。
同名の引数なし／ジェネリック宣言によるオーバーロードや、集合の入れ子参照は許可しません。

集合名自体は FailureId ではなく、resolve の handler 名には使用できません。対象 binding の
最新 write から静的に発生しうる個別の FailureId を指定してください。集合演算は未導入です。`@attr.handled` は上記 Phase 1 で廃止しました。

## runtime failure 契約検証（Phase 7）

宣言済みfailureは引き続きイベントとして保持し、statement単位で継続できます。unresolvedであること自体は契約違反ではなく、root programは未処理イベントを保持できます。

builtinは引数評価後、実装自身が送出したRaisedFailureだけを、具体化済みのsig契約と選択された実装のruntime契約を扱う `builtin_failure_contract` で照合します。caller-visible な静的 conditional contract とは区別します。直接builtin aliasやcustom builtinも自身のsig契約で判定し、callerの宣言で救済しません。未宣言failureは通常イベントを作らず、fatalな `FailureContractViolation` として停止します。Python内部例外はこの型へ変換しません。

ユーザー関数は戻り値をcallerへ渡す直前に、CallFrameのunresolved pendingを自身のsig契約と照合します。callee由来イベントも対象ですが、resolved履歴は対象外です。正常値・Unit・NoValueのいずれでも同じ検証を行います。合法なイベントは同じIDのまま伝播します。違反時は既存履歴をunresolvedのまま残し、通常のpending伝播を停止します。current frameは例外経路でも復元します。

Violationはresolveの対象ではありません。handler中の違反はfatalで、元の原因eventをresolvedにはしません。診断にはfailure、origin、違反境界名、call ID、宣言集合、存在する場合event IDを含めます。内部RuntimeContextの `last_contract_violation` で参照できます。公開ExecutionResultとmain表示への統合はPhase 8です。

forceで実際に評価されたbuiltinとユーザー関数には同じ境界検証が適用されます。Thunkの潜在契約照合とforce時のcall帰属はPhase 9で統合しました。returnはNoValueでも関数を終了します。

## 公開実行結果（Phase 8）

`ginger.pipeline.run(source)`、`execute(program)`、`ginger.eval.eval_program(program)` は正式な実行結果 `ExecutionResult` を返します。旧環境辞書の参照 `eval_program(program)[name]` は `eval_program(program).environment[name]` へ移行してください。dict互換の振る舞いは追加していません。

```python
from ginger.pipeline import run

result = run("var x: Int = 3")
print(result.environment["x"].value)
for event in result.unresolved_events:
    frame = result.call_frames[event.call_id]
    print(event.event_id, event.origin, frame.function_name)
if result.contract_violation is not None:
    print(result.contract_violation)
```

取得可能な情報:

- `environment`: 正常終了または契約違反で停止した時点のトップレベル環境。確定済み値と未初期化bindingを保持し、失敗した値を捏造しません。関数ローカル環境は含みません。
- `failure_history`: resolvedを含む全FailureEventの発生順tuple。event ID、発生call ID、caused_byをそのまま保持します。
- `unresolved_events`: 履歴のstatusから毎回導出するtuple。同種failureも別イベントです。
- `call_frames`: call IDからCallFrameを取得できる読み取り専用mapping。終了済みframeとparent関係も保持します。
- `incomplete_statements`: call ID、scope、statement index/kind、原因event IDを持つ既存記録のtuple。
- `contract_violation`: 違反がなければNone。違反時は `ContractViolationSnapshot` にfailure ID、origin、違反call ID、境界名・種別、宣言契約、任意のevent IDを保持します。

RuntimeContextは実行中の状態、ExecutionResultは終了時点のsnapshotです。履歴と未完遂記録は不変レコードのtuple、frame対応表はコピーした読み取り専用mapping、違反情報は例外から切り離したfrozen dataclassです。環境対応表もコピーして読み取り専用にします。Cell は frozen binding record ですが、binding や Ginger 値の payload は deep copy / deep freeze しません。

unresolvedだけなら正常に完走して結果を返します。契約違反はGingerプログラムを即停止しますが、公開APIは停止時点の結果を返します。ユーザー関数境界の違反では原因eventを履歴に残し、builtin未宣言failureではeventを作りません。違反で伝播が止まったeventはroot pendingに未到達でも `unresolved_events` に含まれます。正常完走時もraw pendingにはresolved参照が残り得るため、現在の未解決状態はevent.statusで判定します。

Python内部例外、parse/typecheckエラーは結果へ隠さず従来の例外として送出します。内部 `_eval_program_with_context` は評価・テスト用の例外経路を維持します。コンパイル診断はruntime結果へ統合しません。

mainはunresolvedイベントを1件ずつstderrへ表示し、failure名・event ID・origin・call IDを含めます。resolved履歴は自動表示しません。契約違反もstderrへ専用診断を出し終了コード1、正常完走はunresolvedの有無によらず0です。既存の静的警告もstderrへ移しました。Python内部例外は隠しません。

Phase 9でreturnの既存終了規則を確定し、Thunk/forceの潜在契約・call帰属を統合しました。

## returnと遅延評価（Phase 9）

`return expr` に到達すると、Value/NoValueにかかわらず現在の関数を終了します。NoValueでも後続文や第二returnは実行せず、静的解析のreturn以降到達不能という規則を維持します。NoValueは原因event IDとともにcallerへ返り、callerの依存statementを未完遂にした後、次の独立statementで継続します。正常値・Unit・NoValue を caller へ返す前には関数の failure 契約を検証します。評価途中の EvalError や Python 内部例外ではこの検証へ進まず、元の例外を送出します。

正常値とpending failureは共存し、正常Unit `Value(None)` とNoValueは別です。未初期化bindingの値を別変数のinitializer・print・returnなどが要求すると EvalError で停止します。原因event IDはbindingに保持しますが、NoValueとして伝播せず、新eventも生成しません。

Thunkは非memoizedです。作成時には式を実行せず、FailureEventも生成しません。作成時のlexical environmentと、sigtype に宣言された潜在failure契約を保持します。forceごとに再評価するため、実際に同じfailureが再発すれば別eventになります。既存の環境capture方式は変更していません。

force時は通常のEvalResult経路を使います。NoValueなら親演算を実行せず、正常値とpendingが共存するなら両方を保持します。builtinとユーザー関数の契約検証を通した後、今回のforce中に新しく生じたunresolved eventを、Thunkが保持する宣言契約およびforce引数の公開Thunk型の潜在契約に照合します。契約外なら境界種別 `thunk`、境界名 `force` のFailureContractViolationとして停止し、既存eventを履歴へ残します。

Phase 2.5 の builtin return 時の保存契約 subset 検査後も、この force 時の二重の failure 契約検証を維持します。Phase 3A では保存 metadata の契約超過を read / argument / force 開始時にも検出し、実 failure が出なくても停止します。その検証後に成功値だけを value contract で検査し、違反は `ExecutionResult.value_contract_violation` に記録します。FailureContractViolation と ValueContractViolation は別の診断です。

Thunkが未初期化bindingをcaptureすること自体は許可します。forceがその値を実際に要求すると同じ読み出し境界で EvalError により停止し、過去の原因eventを再発生させず、新しいFailureEventや潜在failureとして扱いません。lexical environment snapshotは維持するため、capture後に元のvarを回復しても、snapshot内の未初期化bindingをforceで読むと停止します。

force専用CallFrameは追加していません。builtin failureはforce実行中のcurrent callへ帰属し、Thunk内のユーザー関数呼び出しは通常のchild frameを作ります。lexical environmentを作成元から取得してもcall identityを作成元へ戻しません。

force中に生成されたeventがbindingのwrite失敗の原因になれば、resolveでそのbindingを回復できます。handler内forceの新eventには通常どおりcaused_byが付き、対象が回復しなければ元eventもunresolvedのままです。Python内部例外は通常の例外として表面化し、Violationは既存のExecutionResult.contract_violationへ、その他の履歴・frame・未完遂記録も既存フィールドへ公開します。公開結果フィールドは変更していません。

### 数値型の名称に関する調査（今回の実装変更なし）

現在の Int64 は `-(2^63-1)..+(2^63-1)` です。一般的な signed 64-bit integer は `-2^63` も含みます（例: [Rust i64 の公式仕様](https://doc.rust-lang.org/std/primitive.i64.html)）。Ginger の対称範囲は、最小値にも neg を failure なしで適用できる設計を支えます。Ord や Int → Int64 widening 自体に対称性は必要ありません。標準の範囲へ拡張すると neg の最小値ケースに failure または別の処理規則が必要になるため、今回は範囲を維持します。

| 候補 | 利点 | 欠点 |
|---|---|---|
| Int64 | 短く既存コードと互換、64ビット相当の大きさが伝わる | 標準 signed 64-bit の全域と誤解しやすく、`-2^63` の除外を明記する必要がある |
| WideInt | Int より広い実用整数型だと伝わる | ビット数・対称性・具体的な範囲が名前から分からない |
| SymmetricInt64 | 対称範囲とビット数が最も明確 | 長く、一般的な数値型名としては馴染みが薄い |

提案は、互換性を優先して現時点では Int64 を維持し、型表と相互運用境界で範囲を明示することです。将来の破壊的変更で契約の明確さを優先するなら SymmetricInt64 が候補です。改名だけなら neg・Ord・widening の意味を変える必要はありませんが、型注釈・catalog・外部APIの移行は必要です。Ginger Int64 から通常の signed 64-bit への値変換は全域で可能で、逆方向は `-2^63` を明示的に拒否する必要があります。Python int 表現からメモリレイアウトやABI互換性は保証されません。

将来の全 binary64 型は、Float と同じ精度でも、許容値と演算・比較契約が異なるため別型として妥当です。正規化数、±0、±subnormal、±Infinity、NaN を許容する想定です。NaN は通常の数値比較で順序付けできません。既存の3値 Ordering を返す cmp にそのまま流すと誤分類するため、未順序を表す比較API、または明示的な total-order 比較を設計する必要があります。[Rust f64 の total_cmp](https://doc.rust-lang.org/std/primitive.f64.html#method.total_cmp) は IEEE 754 の totalOrder に従い、NaN と符号付きゼロも順序付けますが、通常の等値比較とは一致しません。既存の Ord / eq とこの違いをどう整合させるかは新型の設計時に決めます。

| 候補 | 利点 | 欠点 |
|---|---|---|
| Float64 | 短く、一般的で精度が分かる | 現在の Float も binary64 のため、違いが精度ではなく値契約だと伝わりにくい |
| IEEEFloat64 | IEEE の特殊値を扱う意図が比較的明確 | 長く、名前だけで丸めモードや例外まで全面準拠する印象を与えうる |
| Binary64 | 表現形式を正確に示し、Float の実用値域と区別できる | IEEE 用語の知識が必要で、比較・failure の方針までは伝わらない |

提案は Binary64 を第一候補、使い慣れた命名を重視するなら Float64 とし、どちらも値契約を明示することです。Float → 新型は全域で値を保存でき、逆方向は NaN / Infinity を拒否する明示変換が必要です。変換失敗の契約、NaN payload・signaling NaN の保持、演算時の特殊値の伝播、比較APIは未決定です。今回、Int64 の改名も新型・変換APIの追加も行っていません。


### resolve 式による代替値の生成

`resolve <式> { FailureName { return <代替値> } }` は、初期化式、再代入の右辺、関数の return 式、呼び出し引数などで使えます。
文の先頭の `resolve x { ... }` は従来の binding 回復文として解釈します。式として単独で使う場合は括弧で囲みます（式文の型の規則は従来どおりです）。

```ginger
var x: Float = 8.0
x = resolve div(1.0, 0.0) {
    DivideByZero {
        return x
    }
}
print<Float>(x) // 8.0
```

右辺の評価が完了するまで代入先は更新されないため、このハンドラは古い正常値を読めます。
元の式が正常値を生成した場合、その値を返し、ハンドラは実行しません。
正常値を生成しなかった場合は、既存の失敗伝播と同じく最新の関連イベントを直接原因として、その種類に対応するハンドラを実行します。以前の独立した pending イベントは回復対象にしません。

ハンドラ内の `return` は、その resolve 式だけの代替値を指定し、後続処理を実行しません。関数の return とは別の制御として扱い、ネスト時には最も内側のハンドラに対応します。ハンドラ内で呼び出した関数の return は従来どおり関数を終了します。

各 failure ハンドラには独立したスコープがあります。外側の変数は参照できます。直接代入できるのはそのハンドラで宣言した `var` だけです。`let` と `var` の宣言は外側や兄弟ハンドラから見えず、既に見える名前の再宣言は従来どおり型エラーです。ネストした式ハンドラからは、親ハンドラの変数も読み取り専用です。関数呼び出しの副作用は従来どおりです。

式はハンドラの `return` で代替値を生成します。文の `resolve x` は既存変数の失敗を扱い、ハンドラ内で `x` に正常な値を書き込むと回復します。

| ハンドラの結果 | resolve 式の値 | 元イベント |
|---|---|---|
| 正常な代替値を return | 代替値 | resolved |
| return 式が failure | NoValue | unresolved |
| 対応ハンドラなし | NoValue | unresolved |

各式ハンドラは自身の `return` が必須で、省略すると型検査エラーです。対応するハンドラがない場合や return 式が失敗した場合は従来どおり NoValue が伝播します。NoValue を再代入すると var は失敗状態になり、独立した後続文は継続します。その var の読み出しは原因イベント ID 付きで致命的停止します。ハンドラ内の新イベントは独立に記録し、`caused_by` で元イベントを参照します。代替値生成に失敗した場合も両方の履歴と関連 ID を保持します。正常な代替値を返せても、ハンドラ内の別の failure は未解決のまま残ります。

代替値の型は元の式の型と整合する必要があります。既存の widening は利用できますが、新しい暗黙変換はありません。型違反や致命的な読み出し停止は通常の failure として捕捉しません。

resolve 式では回復可能な failure も発生可能性として sig に宣言します。ハンドラ内の failure も含みます。

```ginger
sig calculate() -> Float {
    failure { DivideByZero, FloatOverflow, FloatUnderflow }
}
func calculate() {
    return resolve div(1.0, 0.0) {
        DivideByZero { return 0.0 }
    }
}
```

既存の resolve 文の構文・回復条件・静的解析は維持しています。式形式の回帰テストは `tests/test_resolve_expression.py` にあります。
