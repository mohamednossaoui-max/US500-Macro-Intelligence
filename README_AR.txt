2026-12-24 — Market Breadth: HTTP Error 404 في 1 - Historical Collector

السبب: fja05680/sp500 أعاد تسمية ملف العضوية في ديسمبر 2026 من
  "S&P 500 Historical Components & Changes (Updated).csv"  إلى  "S&P 500 Historical Components.csv"
فصار الرابط القديم 404. (وكان الملف القديم متوقفًا عند 2026-08-18، وهو سبب تجمّد Breadth منذ أغسطس.)

الملفات (احتفظ بنفس المسارات):
  tests/market_breadth/market_breadth_historical_collector_v1.py   الرابط الجديد أولًا ثم القديم احتياطًا؛ عند فشل الكل تُذكر كل الأسباب
  tests/market_breadth/test_membership_cross_validation_v1.py      الرابط الجديد
  tests/test_breadth_collector_run_v1.py                           اختباران جديدان

بعد التطبيق شغّل Market Breadth ثم الـ Master. ستمتد العضوية حتى 2026-12-04 (بدل 2026-08-18)،
وقد تنخفض نسبة التغطية قليلًا لأسهم غُيّر رمزها في Yahoo (تُقاس وتُسجَّل ولا تُسقط التشغيل).
