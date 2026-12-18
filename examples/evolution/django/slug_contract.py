"""Exercise the original function in isolation without importing the Django application."""
import ast
import re
import unicodedata
from pathlib import Path

tree = ast.parse(Path("django/utils/text.py").read_bytes())
node, = (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "slugify")
assert [ast.unparse(d) for d in node.decorator_list] == ["keep_lazy_text"]
node.decorator_list = []
env = {"re": re, "unicodedata": unicodedata}
exec(compile(ast.Module(body=[node], type_ignores=[]), "text.py", "exec"), env)
slugify = env["slugify"]


def test_edges():
    assert slugify("__ --Hello, World--- __") == "hello-world"


def test_empty():
    assert slugify("__----___") == ""


def test_inner_dash():
    assert slugify("A_b  C -- D") == "a_b-c-d"


def test_unicode():
    assert slugify("你好 Déjà", allow_unicode=True) == "你好-déjà"


def test_ascii():
    assert slugify("Crème brûlée") == "creme-brulee"
