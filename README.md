# P2P Updater

Binance USDT/INR P2P की सार्वजनिक लिस्टिंग पढ़कर Telegram पर अलर्ट भेजने वाला Python worker। यह कोई ऑर्डर या भुगतान नहीं करता।

## फ़िल्टर

- कीमत **₹102 से कम** प्रति USDT। सीमा `MAX_PRICE_INR` से बदलें।
- उपलब्ध राशि का ₹2,000–₹15,000 से मेल होना चाहिए।
- सभी पेमेंट तरीके UPI, Digital eRupee, IMPS, Google Pay, Paytm, PhonePe या Bank Transfer (India) में से हों। Lightning UPI सहित कोई अन्य तरीका हो तो पूरी लिस्टिंग छोड़ दी जाती है।
- अतिरिक्त KYC का फ़्लैग 0 होना चाहिए। अतिरिक्त खरीदार शर्तें, remarks, auto-reply या निर्देश मिलने पर लिस्टिंग छोड़ दी जाती है। इससे कुछ सामान्य लिस्टिंग भी छूट सकती हैं।
- API में दिखाई देने वाली शर्तें ही जाँची जा सकती हैं। विक्रेता बाद में शर्त बता सकता है। ऑर्डर से पहले Binance पर शर्तें पढ़ें।

लगभग हर 5 सेकंड जाँच शुरू होती है। नेटवर्क, सेवा की सीमा और त्रुटियों पर अंतर बढ़ सकता है। डिफ़ॉल्ट पहले 3 पेज हैं। एक लिस्टिंग और कीमत का अलर्ट प्रति सदस्य एक बार भेजा जाता है।

## Environment variables

| नाम | आवश्यक | मान |
| --- | --- | --- |
| TELEGRAM_BOT_TOKEN | हाँ | @BotFather से मिला अपना bot token |
| DATABASE_URL | होस्टिंग पर सुझाया गया | PostgreSQL connection URL, जैसे प्रदाता का दिया हुआ `postgresql://...`। इससे सदस्य और भेजे गए अलर्ट रीस्टार्ट के बाद रहते हैं। |
| MAX_PRICE_INR | वैकल्पिक | डिफ़ॉल्ट `102`, तुलना सख्ती से कम है |
| P2P_PAGES | वैकल्पिक | डिफ़ॉल्ट `3`, 1 से 10 पेज |
| DB_PATH | वैकल्पिक | DATABASE_URL न हो तो SQLite फ़ाइल का पथ, डिफ़ॉल्ट `data/bot.sqlite3` |

Heroku की फ़ाइलें अस्थायी होती हैं। वहाँ स्थायी सदस्य सूची के लिए DATABASE_URL दें। Koyeb पर PostgreSQL या स्थायी volume पर DB_PATH इस्तेमाल करें। टोकन और database URL GitHub पर अपलोड न करें।

## Heroku

1. ऐप को GitHub रिपॉजिटरी से deploy करें। Python buildpack इस प्रोजेक्ट की requirements.txt और .python-version इस्तेमाल करता है।
2. Settings → Config Vars में TELEGRAM_BOT_TOKEN और DATABASE_URL दें। MAX_PRICE_INR=102 और P2P_PAGES=3 वैकल्पिक हैं।
3. Resources में **worker** की एक instance चालू करें। Procfile में `worker: python -u bot.py` है। Worker चलाने के लिए चुनी हुई योजना में शुल्क लग सकता है।

## Koyeb

1. GitHub रिपॉजिटरी चुनकर **Worker** service बनाएँ। Dockerfile चुन सकते हैं। Run command `python -u bot.py` है।
2. Environment variables में TELEGRAM_BOT_TOKEN और DATABASE_URL दें। वैकल्पिक MAX_PRICE_INR और P2P_PAGES भी दे सकते हैं।
3. PostgreSQL न हो तो स्थायी volume पर DB_PATH सेट करें। एक ही token के लिए एक worker चलाएँ।

## Telegram

@BotFather में /newbot से token लें। हर उपयोगकर्ता बॉट की निजी चैट में /start भेजे। /stop अलर्ट बंद करता है, /status स्थिति बताता है, /test डेमो भेजता है। उपयोगकर्ता के पहले संदेश के बिना Telegram बॉट उसे संदेश नहीं भेज सकता।

## लोकल परीक्षण

Python 3.12 के साथ `python -m unittest -v` चलाएँ। स्थानीय रन के लिए .env.example के अनुसार environment variable सेट करें और `python bot.py` चलाएँ। Docker Compose के लिए .env.example को .env में कॉपी करके token भरें और `docker compose up -d --build` चलाएँ।

## डेटा स्रोत

Binance का सार्वजनिक वेबसाइट search endpoint अनौपचारिक है और बदल या बंद हो सकता है। लागू उपयोग की शर्तें और अनुरोध सीमाएँ देखें। सेवा उपलब्ध न होने पर बॉट बढ़ते अंतराल पर फिर प्रयास करता है। Binance खाता या ट्रेडिंग अनुमति आवश्यक नहीं है।
