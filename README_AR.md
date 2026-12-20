# إصلاح جامع Initial Jobless Claims — DOL 403 / FRED-ALFRED

## الملفات المعدلة
- `economic_official_sources_v1.py`
- `tests/test_economic_official_ingestion_v1.py`

لا يستبدل هذا الإصلاح ملفات BLS/FRED السابقة، ولا يغير ملفات البيانات المنشورة أو الـmanifest.

## المشكلة
بيئة GitHub Actions لا تستطيع الوصول إلى:
- `https://www.dol.gov/ui/data.pdf`
- `https://oui.doleta.gov/unemploy/claims_arch.asp`
- ملف PDF الأسبوعي المتوقع على `oui.doleta.gov`

كلها تعيد HTTP 403. لذلك يفشل جامع DOL قبل الحصول على الإصدار الأسبوعي.

## الإصلاح
عند فشل جميع مسارات DOL، يحاول الجامع استخدام FRED/ALFRED كسجل بديل موثق لسلسلة ICSA، مع اشتراط:
- هوية السلسلة ICSA، عنوان Initial Claims، التردد Weekly، التعديل Seasonally Adjusted والوحدة Number.
- ملاحظات السلسلة تحدد U.S. Employment and Training Administration.
- سجل الإصدار مرتبط بتقرير Unemployment Insurance Weekly Claims ومنشؤه نطاق DOL/ETA الرسمي.
- تاريخ أحدث إصدار منشور لا يتجاوز اليوم.
- أحدث ALFRED vintage يساوي تاريخ الإصدار نفسه.
- آخر تحديث للسلسلة لا يسبق تاريخ الإصدار ولا يقع في المستقبل.
- أحدث ملاحظة أسبوعية رقمية متاحة ضمن نافذة النسخة المعتمدة.

لا يتم استنتاج تاريخ الإصدار من يوم الخميس، ولا يتم قبول بيانات قديمة كإصدار جديد. إذا فشل أي شرط، يبقى `SOURCE_ERROR` ويُمنع الدمج.

## خطوات التطبيق
1. فك الضغط.
2. استبدل `economic_official_sources_v1.py` في جذر المستودع.
3. استبدل `tests/test_economic_official_ingestion_v1.py`.
4. لا تحذف أو تستبدل `economic_bls_fred_metadata_v1.py`؛ إصلاح BLS السابق يبقى كما هو.
5. تأكد من وجود GitHub Secret باسم `FRED_API_KEY` (لا تشارك قيمته).
6. شغّل:
   ```bash
   python -m py_compile economic_official_sources_v1.py economic_bls_fred_metadata_v1.py economic_official_ingestion_v1.py
   python -m pytest -q tests/test_economic_official_ingestion_v1.py -k claims
   ```
7. شغّل التدقيق/الـaudit أولاً، ولا تشغّل merge إلا إذا أصبحت `INITIAL_JOBLESS_CLAIMS` بحالة `CURRENT` أو `NEW_RELEASE` أو `REVISION` و`source_verification=VERIFIED`.

## نتائج الاختبار
- `py_compile`: نجح.
- اختبارات claims: `17 passed`.
- الاختبارات الجديدة تحاكي استجابات FRED/ALFRED؛ لم يتم إجراء اتصال حي من بيئة التطوير. يجب اعتماد نتيجة GitHub Actions الحية قبل الدمج.
