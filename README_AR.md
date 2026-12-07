# BLS 403 -> FRED/ALFRED fallback fix (v1)

## الملفات
- `economic_official_sources_v1.py` — استبدل الملف الموجود في جذر المشروع.
- `test_economic_official_ingestion_v1.py` — انسخه إلى `tests/` باسم `test_economic_official_ingestion_v1.py`.

## سبب الإصلاح
في النسخة المرفقة، `collect_bls()` كان ينتقل إلى FRED/ALFRED عند `MetadataError` أو `ET.ParseError` فقط. أضفنا التعامل الصريح مع أخطاء النقل `requests.RequestException` أيضاً. هذا يضمن أن HTTP 403 في مسار بيانات الإصدار لا يمنع محاولة التحقق المستقلة عبر FRED/ALFRED.

## ضمانات السلامة
- لا نستخدم شهر ملاحظة BLS كتاريخ إصدار بديل.
- لا نخمن تاريخ الإصدار أو وقت النشر.
- لا نقبل بيانات BLS إلا إذا نجح تحقق FRED/ALFRED من تعريف السلسلة، مصدر الإصدار، تاريخ الإصدار، vintage، وتطابق القيم التاريخية.
- إذا فشل FRED أو لم يوجد `FRED_API_KEY` تبقى الملاحظة `METADATA_UNVERIFIED` مع تسجيل سبب فشل FRED؛ لا يتم تمريرها إلى merge.

## خطوات التطبيق
1. استبدل `economic_official_sources_v1.py` في جذر المستودع.
2. استبدل `tests/test_economic_official_ingestion_v1.py` داخل `tests/`.
3. تأكد من وجود GitHub Secret باسم `FRED_API_KEY` (لا تضع المفتاح في الكود ولا ترسله في المحادثة).
4. نفّذ الاختبارات:

```bash
python -m py_compile economic_official_sources_v1.py economic_bls_fred_metadata_v1.py economic_official_ingestion_v1.py
python -m pytest -q tests/test_economic_official_ingestion_v1.py
```

5. شغّل أولاً `python economic_official_ingestion_v1.py --mode audit` ثم راجع `economic_official_staging/audit.json` و`comparison.csv`.
6. لا تشغّل `--mode merge` إلا إذا أصبحت مؤشرات BLS الثلاثة `CURRENT` أو `NEW_RELEASE` أو `REVISION` مع `verification_status=VERIFIED`.

## نتائج التحقق في بيئة الفحص
- `py_compile`: PASS
- `tests/test_economic_official_ingestion_v1.py`: 54 passed
- ظهرت 5 تحذيرات FutureWarning غير مانعة.

لم يتم الاتصال الحي بـ BLS أو FRED أثناء الاختبار؛ اختبارا Regression يحاكيان HTTP 403 ويثبتان أن fallback يُستدعى، وأن فشل FRED يبقي البيانات غير موثقة.
