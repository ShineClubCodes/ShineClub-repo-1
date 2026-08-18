# Auth Testing Playbook (ShineClub BI)

Custom email/password JWT auth. Cookies: access_token (15m) + refresh_token (7d), httpOnly.

## Admin
- Email: shop.shineclub@gmail.com
- Password: ShineClub@2026

## Step 1: MongoDB
mongosh
use test_database
db.users.find({role: "admin"}).pretty()
Verify bcrypt hash starts with `$2b$`, unique index on users.email.

## Step 2: API
curl -c cookies.txt -X POST http://localhost:8001/api/auth/login -H "Content-Type: application/json" -d '{"email":"shop.shineclub@gmail.com","password":"ShineClub@2026"}'
curl -b cookies.txt http://localhost:8001/api/auth/me
Login returns user + sets cookies; /me returns same user via cookies.

## Protected CRUD (require auth cookie)
curl -b cookies.txt http://localhost:8001/api/orders
curl -b cookies.txt http://localhost:8001/api/stats/overview
Unauthenticated calls to these must return 401.
