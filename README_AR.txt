إصلاح 2026-12-20: INITIAL_JOBLESS_CLAIMS SOURCE_ERROR (HTTP 403 من oui.doleta.gov)

1) economic_official_sources_v1.py
   - إذا حُجبت صفحات جدول/أرشيف DOL (403) يُستخدم رابط ملف الإصدار الرسمي المتوقع
     https://oui.doleta.gov/press/YYYY/MMDDYY.pdf حسب جدول الخميس 8:30 ET (ويُنقل للأربعاء إذا كان الخميس عطلة فيدرالية).
   - يجب أن يطابق تاريخ الإصدار داخل الملف نفسه (embargo) التاريخ المتوقع، وإلا يفشل التشغيل (لا قبول صامت).
   - إذا حُجبت كل المصادر تتضمن الرسالة الأسباب الثلاثة (primary / schedule index / expected PDF).
2) economic_official_ingestion_v1.py
   - لا يُحجب التشغيل بسبب مصدر محجوب إذا كانت قاعدتك تحوي فعلًا آخر إصدار ممكن (الخميس الأحدث المعدّل للعطل). وإلا يبقى الحجب.
3) tests/test_economic_official_ingestion_v1.py (مع تصحيح اختبار NFP السابق): 12 اختبارًا جديدًا.
ضع الملفات في أماكنها (الاختبار داخل tests/ وليس الجذر).
