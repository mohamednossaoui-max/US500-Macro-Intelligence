2026-12-25 — FUTURE EVIDENCE DETECTED (COT): فشل Rebuild Integrated Intelligence Layers

الصفّان: COT Asset Manager / COT Leveraged Money، observation_date=2026-12-21، available_at=2026-12-28، as_of=2026-12-25.
السبب: cot_historical_collector_v1.py يحسب availability = observation + 7 أيام دائمًا. في أسبوع عطلة الميلاد غيّرت CFTC الجدول:
الصف (21 ديسمبر) كان موجودًا فعلًا في الملف المحمّل يوم 25 ديسمبر بينما obs+7 = 28 ديسمبر، فاعتُبر "دليلًا من المستقبل" وتوقف الـ pipeline.

الإصلاح: conservative_availability — القاعدة +7 أيام كما هي للصفوف القديمة، لكن التوفر لا يتجاوز تاريخ الجمع (صف لا يمكن أن يكون في الملف قبل أن تنشره CFTC)، ويبقى أكبر من تاريخ الملاحظة.
الملفات: cot_historical_collector_v1.py (الجذر)، tests/test_cot_availability_v1.py (ثلاثة اختبارات).
بعد التطبيق شغّل COT Historical ثم COT Positioning Analyzer ثم الـ Master.
