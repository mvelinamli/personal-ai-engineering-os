#!/usr/bin/env bash
# Her test dosyasını AYRI süreçte koşturur (ADR-014). `pytest-timeout --timeout-method=thread`
# takılmada tüm pytest sürecini `os._exit` ile öldürür; ayrı süreç, takılan dosyanın yalnız
# kendisini kaybettirir. Çıkış kodu her zaman 0'dır (bilgi amaçlı); özet tablosu yazdırılır ve
# $GITHUB_STEP_SUMMARY'ye eklenir. Kullanım: ci_per_file_pytest.sh [dosya...]  (daemon/ içinden)
set -u
if [ "$#" -gt 0 ]; then
  files=("$@")
else
  files=()
  while IFS= read -r f; do files+=("$f"); done < <(find tests -name 'test_*.py' | LC_ALL=C sort)
fi
passed=(); failed=(); timedout=(); skipped=()
for f in "${files[@]}"; do
  log="$(mktemp)"
  echo "=== $f"
  uv run pytest "$f" -q -rfE --tb=short --timeout="${PYTEST_FILE_TIMEOUT:-90}" \
    --timeout-method=thread -p no:cacheprovider 2>&1 | tee "$log"
  rc="${PIPESTATUS[0]}"
  if grep -q "Timeout" "$log"; then
    timedout+=("$f (rc=$rc)")
  elif [ "$rc" -eq 0 ]; then
    passed+=("$f")
  elif [ "$rc" -eq 5 ]; then
    skipped+=("$f (hepsi atlandı/toplanmadı)")
  else
    failed+=("$f (rc=$rc)")
  fi
  rm -f "$log"
done
summary() {
  echo "### pytest dosya başına özet"
  echo "| durum | dosya sayısı |"
  echo "|---|---|"
  echo "| geçti | ${#passed[@]} |"
  echo "| atlandı (rc=5) | ${#skipped[@]} |"
  echo "| kırıldı | ${#failed[@]} |"
  echo "| zaman aşımı | ${#timedout[@]} |"
  if [ "${#failed[@]}" -gt 0 ]; then echo; echo "**Kırılan:**"; printf -- '- %s\n' "${failed[@]}"; fi
  if [ "${#timedout[@]}" -gt 0 ]; then echo; echo "**Zaman aşımı:**"; printf -- '- %s\n' "${timedout[@]}"; fi
}
summary
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then summary >> "$GITHUB_STEP_SUMMARY"; fi
exit 0
