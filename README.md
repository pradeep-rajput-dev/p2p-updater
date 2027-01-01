# P2P Updater

## फ़ाइल संरचना

- `app/` में बॉट, सदस्यता, भुगतान, प्रबंधन और टेस्ट की Python फ़ाइलें हैं।
- रूट में `.env.example`, `requirements.txt`, `requirements-migration.txt`, `Procfile`, `Dockerfile` और `compose.yaml` हैं।
- `.env` में स्थानीय environment variables रखें। Heroku और Koyeb में इन्हें उनके environment settings में भरें।


Binance USDT/INR की सार्वजनिक P2P लिस्टिंग से Telegram पर सदस्यता आधारित अलर्ट भेजने वाला Python worker। बॉट कोई ऑर्डर या भुगतान नहीं करता।

## अलर्ट के नियम

- कीमत ₹102.50 से कम प्रति USDT। सीमा MAX_PRICE_INR से बदलें।
- विज्ञापन की न्यूनतम राशि ₹900 से ₹20,000 के बीच होनी चाहिए, दोनों सीमाएँ शामिल हैं। अधिकतम ऑर्डर राशि पर अलग सीमा नहीं है। संदेश में केवल उपलब्ध USDT और ऑर्डर की सीमाओं से निकली वर्तमान उपलब्ध सीमा दिखती है।
- सभी पेमेंट तरीके UPI, Digital eRupee, IMPS, Google Pay, Paytm, PhonePe या Bank Transfer (India) में से होने चाहिए। Lightning UPI सहित अन्य तरीके मिलने पर विज्ञापन छोड़ दिया जाता है।
- अतिरिक्त KYC का फ़्लैग 0 होना चाहिए। अतिरिक्त शर्तों और निर्देशों वाले विज्ञापन छोड़ दिए जाते हैं। केवल स्पष्ट रूप से सामान्य पेमेंट संबंधी remarks जैसे “Pay via UPI only” दिखाए जाते हैं। अपरिचित शर्तें मिलने पर विज्ञापन छोड़ दिया जाता है। API से दिखने वाली शर्तें ही जाँची जा सकती हैं। Binance पर ऑर्डर से पहले शर्तें स्वयं देखें।
- लगभग हर 2 सेकंड जाँच शुरू होती है। नेटवर्क या सेवा की सीमा से समय बढ़ सकता है। डिफ़ॉल्ट पहले 3 पेज हैं। एक विज्ञापन और कीमत का अलर्ट प्रति सदस्य एक बार भेजा जाता है।

## सदस्यता

MongoDB में यूज़र, प्लान, समाप्ति, इतिहास और भेजे गए अलर्ट रहते हैं। /start अलर्ट चालू करता है। सक्रिय सदस्यता होने पर ही वास्तविक अलर्ट भेजे जाते हैं। /stop अलर्ट बंद करता है और सदस्यता की अवधि बनी रहती है।

प्लान starter, basic, standard, premium और ultimate हैं। फिलहाल सभी में एक जैसे P2P अलर्ट मिलते हैं। मासिक कीमतें Razorpay के लिए नीचे दी गई हैं। संचालक भुगतान मिलने के बाद सदस्यता दर्ज कर सकता है। Razorpay चालू करने पर /buy से भुगतान लिंक बनता है और सफल भुगतान पर प्लान अपने-आप चालू होता है।

यूज़र के कमांड

- /start — अलर्ट चालू करें
- /stop — अलर्ट बंद करें
- /status — प्लान और समाप्ति देखें
- /id — अपना Telegram ID देखें
- /plans — उपलब्ध प्लान देखें
- /buy premium — चुने हुए प्लान का Razorpay भुगतान लिंक लें
- /trial — एक बार का ट्रायल लें, यदि चालू है और कोई सक्रिय प्लान नहीं है
- /test — डेमो संदेश देखें

संचालक के लिए होस्टिंग के कंसोल में उदाहरण

    python app/manage.py grant 123456789 premium 30
    python app/manage.py status 123456789
    python app/manage.py revoke 123456789

पहले नंबर को /id से मिले निजी चैट ID से बदलें। उसी सक्रिय प्लान को फिर देने पर उसकी अवधि बढ़ती है। अलग प्लान देने पर नया प्लान उसी समय से शुरू होता है। यूज़र को /start भेजना होगा। सदस्यता समाप्त होने पर अलर्ट अपने-आप रुकते हैं।

## Environment variables

| नाम | ज़रूरत | मान |
| --- | --- | --- |
| TELEGRAM_BOT_TOKEN | आवश्यक | BotFather से मिला टोकन |
| MONGODB_URI | आवश्यक | MongoDB Atlas या अपने MongoDB का connection string |
| MONGODB_DB | वैकल्पिक | डिफ़ॉल्ट p2p_updater |
| MAX_PRICE_INR | वैकल्पिक | डिफ़ॉल्ट 102.50, इससे कम कीमत स्वीकार होती है |
| P2P_PAGES | वैकल्पिक | डिफ़ॉल्ट 3, सीमा 1–10 |
| TRIAL_DAYS | वैकल्पिक | डिफ़ॉल्ट 1 दिन, 0 से ट्रायल बंद |

टोकन और connection string को GitHub पर न डालें। इन्हें होस्टिंग के environment variables में रखें।

## Heroku

1. MongoDB का connection string लें और सुनिश्चित करें कि आपका होस्ट डेटाबेस तक पहुँच सकता है।
2. GitHub से ऐप deploy करें। Settings → Config Vars में ऊपर के आवश्यक मान डालें।
3. Resources में worker की एक instance चालू करें। Procfile का worker python -u app/bot.py चलाता है।
4. सदस्यता देने के लिए Heroku CLI में चलाएँ।

       heroku run -a YOUR_APP python app/manage.py grant 123456789 premium 30

   YOUR_APP को अपने ऐप के नाम से बदलें। status और revoke भी इसी तरह चलाएँ। Worker की hosting पर शुल्क लग सकता है।

## Koyeb और Docker

Koyeb पर GitHub से worker service बनाएँ। Dockerfile या Python runtime इस्तेमाल करें। Environment variables में TELEGRAM_BOT_TOKEN और MONGODB_URI दें। Run command python -u app/bot.py है। एक ही Telegram token के लिए एक worker चलाएँ।

स्थानीय Docker के लिए .env.example की कॉपी .env नाम से बनाएँ, वास्तविक मान भरें और docker compose up -d --build चलाएँ।

## स्थानीय परीक्षण

Python 3.12 में python -m pip install -r requirements.txt और फिर python -m unittest discover -s app -v चलाएँ। बॉट चलाने के लिए environment variables सेट करके python app/bot.py चलाएँ। यूनिट टेस्ट में वास्तविक MongoDB या Telegram की ज़रूरत नहीं है।

## पुराना SQL डेटा

पुराना worker बंद करके पहले डेटाबेस की कॉपी रखें। SQLite के लिए python app/migrate_sql.py --sqlite PATH चलाएँ। PostgreSQL के लिए requirements-migration.txt इंस्टॉल करें, पुराने DATABASE_URL को environment में रखें और python app/migrate_sql.py --postgres चलाएँ। MONGODB_URI भी सेट होना चाहिए। पुराने सदस्य enabled free खाते बनते हैं और भेजे गए अलर्ट की पहचान आयात होती है। सक्रिय भुगतान प्लान के लिए app/manage.py grant चलाएँ।

## डेटा स्रोत

Binance का सार्वजनिक वेबसाइट search endpoint अनौपचारिक है और बदल या बंद हो सकता है। लागू उपयोग की शर्तें और अनुरोध सीमाएँ देखें। त्रुटि पर बॉट बढ़ते अंतराल में फिर प्रयास करता है। Binance ट्रेडिंग अनुमति की ज़रूरत नहीं है।


## Razorpay भुगतान

Razorpay Payment Links से एक बार का प्लान भुगतान लिया जाता है। यह स्वतः हर महीने पैसे काटने वाली recurring subscription नहीं है। बॉट Razorpay से भुगतान की स्थिति समय-समय पर पूछता है। पूरी राशि का भुगतान होने पर प्लान की अवधि जुड़ती है। भुगतान का रिकॉर्ड MongoDB में रहता है।

Heroku Config Vars में ये मान जोड़ें

    RAZORPAY_KEY_ID=आपकी_key_id
    RAZORPAY_KEY_SECRET=आपकी_key_secret

30 दिन की कीमतें Starter ₹1, Basic ₹100, Standard ₹180, Premium ₹280 और Ultimate ₹450 हैं। कीमतें बदलने के लिए `app/razorpay_billing.py` में `MONTHLY_PRICES_INR` बदलें। Razorpay के test और live खाते की keys अलग होती हैं। लाइव भुगतान से पहले test mode में जाँच करें। keys GitHub पर न डालें।

यूज़र /plans से कीमत देखे, /buy premium से लिंक ले और /start से अलर्ट चालू करे। भुगतान के बाद बॉट /status में दिखने वाला प्लान अपडेट करता है। भुगतान की पुष्टि में लगभग 20 सेकंड या सेवा में देरी होने पर अधिक समय लग सकता है। रिफंड और उससे जुड़ी सदस्यता का बदलाव फिलहाल संचालक को संभालना होगा।

आधिकारिक जानकारी https://razorpay.com/docs/api/payments/payment-links/

### अलर्ट का समय

बॉट सामान्य स्थिति में हर 2 सेकंड में लिस्टिंग जाँचता है। नेटवर्क धीमा होने या Binance की सीमा लगने पर जाँच देर से हो सकती है। भेजने से पहले पिछले 4 सेकंड में देखी गई लिस्टिंग की पुष्टि की जाती है। कतार में पुरानी पड़ चुकी सूचनाएँ छोड़ दी जाती हैं। विज्ञापन बनने का समय और विक्रेता के आँकड़े Binance से मिलने पर ही दिखते हैं। सभी समय IST में हैं।

### विज्ञापन की शर्तें

Telegram भेजने से पहले बॉट Binance का अलग विज्ञापन विवरण पढ़ता है। बैंक स्टेटमेंट, अतिरिक्त KYC, PAN, रसीद या अन्य अतिरिक्त शर्त के टैग मिलने पर अलर्ट नहीं भेजता। विवरण न मिलने पर भी अलर्ट छोड़ देता है। स्वीकृत विज्ञापन में उपलब्ध सामान्य पेमेंट संबंधी टिप्पणी मूल भाषा में दिखती है।
