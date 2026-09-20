from equations.cache import EquationCache, make_cache_key


def test_make_cache_key_is_stable_and_order_sensitive():
    key1 = make_cache_key("v2", r"\frac{a}{b}", "#ffffff", 16)
    key2 = make_cache_key("v2", r"\frac{a}{b}", "#ffffff", 16)
    assert key1 == key2

    key3 = make_cache_key(16, "#ffffff", r"\frac{a}{b}", "v2")
    assert key1 != key3


def test_make_cache_key_distinguishes_different_latex():
    key1 = make_cache_key("x^2")
    key2 = make_cache_key("x^3")
    assert key1 != key2


def test_cache_get_set_roundtrip():
    cache = EquationCache(max_entries=10)
    assert cache.get("missing") is None
    cache.set("a", "value-a")
    assert cache.get("a") == "value-a"


def test_cache_evicts_least_recently_used():
    cache = EquationCache(max_entries=2)
    cache.set("a", 1)
    cache.set("b", 2)
    cache.set("c", 3)  # evicts "a" (least recently used)
    assert cache.get("a") is None
    assert cache.get("b") == 2
    assert cache.get("c") == 3


def test_cache_get_marks_entry_as_recently_used():
    cache = EquationCache(max_entries=2)
    cache.set("a", 1)
    cache.set("b", 2)
    cache.get("a")  # "a" is now more recently used than "b"
    cache.set("c", 3)  # should evict "b", not "a"
    assert cache.get("a") == 1
    assert cache.get("b") is None
    assert cache.get("c") == 3


def test_cache_clear():
    cache = EquationCache()
    cache.set("a", 1)
    cache.clear()
    assert cache.get("a") is None
    assert len(cache) == 0
