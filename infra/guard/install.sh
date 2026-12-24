set -eu
cd "$HOME"
umask 077
mkdir -p .bfn-guard
echo "$GUARD_B64" | base64 -d > .bfn-guard/new.py
python3 -m py_compile .bfn-guard/new.py
mv .bfn-guard/new.py .bfn-guard/guard.py
echo "$MONITOR_B64" | base64 -d > .bfn-guard/monitor.new.py
python3 -m py_compile .bfn-guard/monitor.new.py
mv .bfn-guard/monitor.new.py .bfn-guard/monitor.py
systemctl is-active cron
if ! crontab -l >.bfn-guard/cron.prev 2>.bfn-guard/error; then
  grep -qi 'no crontab' .bfn-guard/error || exit 1
fi
{
  sed '/# bfn-disk-guard$/d' .bfn-guard/cron.prev
  echo '* * * * * cd "$HOME" && /usr/bin/python3 .bfn-guard/monitor.py >.bfn-guard/monitor.log 2>&1 # bfn-disk-guard'
  echo '*/5 * * * * cd "$HOME" && /usr/bin/python3 .bfn-guard/guard.py watch >.bfn-guard/watch.log 2>&1 # bfn-disk-guard'
  echo '15 4 * * * cd "$HOME" && /usr/bin/python3 .bfn-guard/guard.py clean >.bfn-guard/clean.log 2>&1 # bfn-disk-guard'
} >.bfn-guard/cron.new
crontab .bfn-guard/cron.new
test "$(crontab -l | grep -c '# bfn-disk-guard$')" -eq 3
echo BFN_CRON_OK
python3 .bfn-guard/guard.py watch
python3 .bfn-guard/guard.py clean
sudo docker compose exec -T backend python manage.py migrate --check
echo BFN_PROD_OK
