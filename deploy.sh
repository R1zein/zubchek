set -eu
cd /opt/zubchek
r=$(mktemp -d /root/fallback.XXXXXX)
cd "$r"
curl -fsSL --retry 2 https://raw.githubusercontent.com/R1zein/zubchek/5e1a6f9a7e1572dddfc3ebd35ce3838f309a9abe/release.tgz -o release.tgz
echo '280783cf8b082f3fe748ded0ef575ba9f1f88a24da1350a02ab95d803c49a6f0  release.tgz' | sha256sum -c -
tar -xzf release.tgz
cd /opt/zubchek
cp backend/routers/analysis.py "$r/previous.py"
cp frontend-dist/index.html "$r/previous.html"
cp "$r/backend/routers/analysis.py" backend/routers/
docker compose build backend > "$r/build.log" 2>&1
docker compose up -d backend </dev/null
for i in $(seq 1 40); do
if curl -fsS --resolve api.zubchek.com:443:127.0.0.1 https://api.zubchek.com/openapi.json -o "$r/schema" && grep -q pixel_fallback "$r/schema"; then break; fi
sleep 2
done
grep -q pixel_fallback "$r/schema"
cp -a "$r/frontend/dist/assets/." frontend-dist/assets/
cp "$r/frontend/dist/index.html" frontend-dist/index.html.new
mv frontend-dist/index.html.new frontend-dist/index.html
curl -fsS --resolve zubchek.com:443:127.0.0.1 https://zubchek.com/ | grep -o index-B9ojCEb5.js
echo DEPLOY_OK
docker compose exec -T db sh -c 'psql -At -U "$POSTGRES_USER" "$POSTGRES_DB"' <<'SQL'
select coalesce(analysis_data::json->>'recommendations_source','unknown'),count(*),min(created_at)::date,max(created_at)::date from reports where analysis_type='z_index_pixel' group by 1 order by 1;
select coalesce(analysis_data::json->>'method','unknown'),count(*) from reports where analysis_type='z_index_pixel' group by 1 order by 1;
SQL

