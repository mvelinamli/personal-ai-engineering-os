"""Ortak sayısal sınırlar (yalnız sabitler; I/O yok)."""

# SQLite INTEGER sınırı altında güvenli üst sınır (sıra no, indeks, ofset): 2**70 gibi değerler
# 500 yerine 422 döner.
INT_MAX = 2**31 - 1
