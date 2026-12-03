# Call examples
curl -X POST "https://functions.yandexcloud.net/d4eh7gdnnvii6kal106e" \
  -H "Content-Type: application/json" \
  -d '{
    "action": "create-ticket",
    "user_id": "test@example.com",
    "category": "feature",
    "text": "Хочу темную тему в личном кабинете"
  }'

curl -X POST "https://functions.yandexcloud.net/d4eh7gdnnvii6kal106e" \ 
     -H "Content-Type: application/json" \ 
     -d '{"action":"list-my-tickets","user_id":"test@example.com"}'
