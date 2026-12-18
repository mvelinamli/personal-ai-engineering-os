"""Python 3.12 function tasks. Only prompts are sent to the model."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CodeCase:
    name: str
    prompt: str
    tests: list[tuple[list[object], object]]


CODE_CASES = {
    "generate-01": CodeCase(
        "dedup",
        "dedup(ids) tamsayı kimlikleri ilk görülme sırasını koruyarak tekilleştirip "
        "liste döndürsün.",
        [
            ([[]], []),
            ([[2, 2, 1, 2]], [2, 1]),
            ([[0, -1, 0]], [0, -1]),
            ([[4]], [4]),
            ([[9, 1, 4, 9, 1, 5]], [9, 1, 4, 5]),
        ],
    ),
    "generate-02": CodeCase(
        "batches",
        "batches(items, size) listeyi sırasıyla size uzunlukta listelere bölüp liste "
        "döndürsün. Son parça kısa olabilir. size <= 0 veya boş girdide [] döndür.",
        [
            ([[], 3], []),
            ([[1, 2, 3], 2], [[1, 2], [3]]),
            ([[1, 2], 1], [[1], [2]]),
            ([[3], 0], []),
            ([[1, 2], -1], []),
        ],
    ),
    "generate-03": CodeCase(
        "merge_windows",
        "merge_windows(windows) sırasız [başlangıç,bitiş] tam sayı aralıklarını "
        "sıralayıp örtüşen veya aynı uçta buluşanları birleştirsin. Artan başlangıç "
        "sırasıyla listelerin listesini döndür.",
        [
            ([[]], []),
            ([[[4, 6], [1, 4]]], [[1, 6]]),
            ([[[1, 8], [2, 3], [6, 9]]], [[1, 9]]),
            ([[[5, 7], [1, 4]]], [[1, 4], [5, 7]]),
            ([[[3, 3], [3, 3]]], [[3, 3]]),
        ],
    ),
    "generate-04": CodeCase(
        "top_tags",
        "top_tags(tags, k) küçük harfli etiket listesinden en sık geçen en fazla k "
        "farklı etiketi listele. Sıklık azalan, eşitlikte alfabetik artan sıra. k <= 0 "
        "için [].",
        [
            ([[], 3], []),
            ([["b", "a", "b", "c"], 2], ["b", "a"]),
            ([["z", "a"], 4], ["a", "z"]),
            ([["a"], -2], []),
            ([["x", "y", "y"], 1], ["y"]),
        ],
    ),
    "generate-05": CodeCase(
        "resolve",
        "resolve(data, path, fallback) iç içe sözlükte noktayla ayrılan anahtar yolunu "
        "izlesin. Eksik anahtarda veya ara değer sözlük değilse fallback, boş yolda "
        "data döndürsün. None geçerli bir değerdir.",
        [
            ([{"a": {"b": 0}}, "a.b", 5], 0),
            ([{}, "x", 7], 7),
            ([{"x": None}, "x", 1], None),
            ([{"a": 2}, "a.b", 4], 4),
            ([{"a": 1}, "", 0], {"a": 1}),
        ],
    ),
    "generate-06": CodeCase(
        "valid_build",
        "valid_build(deps) sözlüğünde her paket adı önkoşul adları listesine eşlenmiş. "
        "Tüm önkoşullar sözlükteyse ve bağımlılık döngüsü yoksa True, aksi halde False "
        "döndür.",
        [
            ([{}], True),
            ([{"a": ["b"], "b": []}], True),
            ([{"x": ["x"]}], False),
            ([{"a": ["b"]}], False),
            ([{"x": [], "a": ["b"], "b": ["a"]}], False),
        ],
    ),
    "fix-01": CodeCase(
        "page",
        "page(items, number, size) 1 tabanlı sayfayı liste olarak döndürmeli. Geçersiz "
        "(<=0) number veya size için [].\ndef page(items, number, size):\n    return "
        "items[number*size:(number+1)*size]",
        [
            ([[1, 2, 3], 1, 2], [1, 2]),
            ([[1, 2, 3], 2, 2], [3]),
            ([[1], 0, 2], []),
            ([[1, 2], 1, -1], []),
            ([[1], 3, 1], []),
        ],
    ),
    "fix-02": CodeCase(
        "port",
        "port(config) yalnızca eksik veya None port için 443 döndürmeli.\ndef "
        "port(config):\n    return config.get('port') or 443",
        [
            ([{}], 443),
            ([{"port": 0}], 0),
            ([{"port": None}], 443),
            ([{"port": 80}], 80),
            ([{"port": ""}], ""),
        ],
    ),
    "fix-03": CodeCase(
        "first_unique",
        "first_unique(text) yalnız bir kez geçen ilk karakterin sıfır tabanlı "
        "indeksini, yoksa -1 döndürmeli.\ndef first_unique(text):\n    for i,c in "
        "enumerate(text):\n        if c not in text[:i]: return i\n    return -1",
        [([""], -1), (["aabb"], -1), (["aab"], 2), (["aba"], 1), (["çii"], 0)],
    ),
    "fix-04": CodeCase(
        "expired",
        "expired(cache, now) sözlüğünde son kullanım zamanı now veya öncesi olan "
        "anahtarların alfabetik sıralı listesini döndürmeli.\ndef expired(cache, "
        "now):\n    return [k for k,t in cache.items() if t < now]",
        [
            ([{}, 0], []),
            ([{"x": 1}, 1], ["x"]),
            ([{"z": 1, "a": 2}, 3], ["a", "z"]),
            ([{"a": 5}, 4], []),
            ([{"x": -1, "y": 0, "z": 1}, 0], ["x", "y"]),
        ],
    ),
    "fix-05": CodeCase(
        "totals",
        "totals(rows) her [kullanıcı,tutar] kaydını toplayıp kullanıcı başına toplam "
        "sözlüğü döndürmeli. Negatif tutarlar dahil.\ndef totals(rows):\n    return "
        "{u:v for u,v in rows}",
        [
            ([[]], {}),
            ([[["a", 1], ["a", 2]]], {"a": 3}),
            ([[["x", 2], ["y", -2]]], {"x": 2, "y": -2}),
            ([[["x", 5], ["x", -5]]], {"x": 0}),
            ([[["a", 0], ["b", 2], ["a", 4]]], {"a": 4, "b": 2}),
        ],
    ),
    "fix-06": CodeCase(
        "lower_bound",
        "lower_bound(values, target) sıralı listede target veya daha büyük ilk değerin "
        "indeksini, yoksa liste uzunluğunu döndürmeli.\ndef lower_bound(values, "
        "target):\n    lo, hi = 0, len(values)\n    while lo < hi:\n        mid = "
        "(lo+hi)//2\n        if values[mid] <= target: lo = mid+1\n        else: hi = "
        "mid\n    return lo",
        [
            ([[], 1], 0),
            ([[1, 2, 2, 3], 2], 1),
            ([[1, 2], 4], 2),
            ([[2, 5], 3], 1),
            ([[2, 2], 2], 0),
        ],
    ),
}
