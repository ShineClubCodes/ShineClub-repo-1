API=$(grep REACT_APP_BACKEND_URL /app/frontend/.env | cut -d= -f2); C=/tmp/cb.txt
curl -s -c $C -X POST $API/api/auth/login -H "Content-Type: application/json" -d '{"email":"shop.shineclub@gmail.com","password":"ShineClub@2026"}' >/dev/null
OUT=$1; echo "{" > $OUT
for r in "all|start=2024-01-01" "2026-09|start=2026-09-01&end=2026-09-30" "2026-10|start=2026-10-01&end=2026-10-31" "2026-11|start=2026-11-01&end=2026-11-30" "2026-12|start=2026-12-01&end=2026-12-31"; do k=${r%%|*}; q=${r#*|}
 echo "\"profit_$k\": $(curl -s -b $C "$API/api/profit/report?$q&refresh=true")," >> $OUT; done
echo "\"money\": $(curl -s -b $C "$API/api/money/summary")," >> $OUT
echo "\"snap_count\": 0}" >> $OUT
