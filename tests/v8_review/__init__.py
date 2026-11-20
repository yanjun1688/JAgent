"""JAgent v8 · 代码评审发现的缺陷复现套件。

与 v8_redteam 同源：发现的缺口一律用 ``known_bug`` 标记，本目录 conftest
把它转成 ``xfail(strict=True)``；**生产代码一行不改**。缺口被修好后用例会
XPASS(strict) 报警——届时删掉标记，把复现用例转正为回归断言。
"""
