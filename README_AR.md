# إصلاح BLS / FRED-ALFRED — v2

## سبب الفشل الذي أثبته ملف التدقيق

في `audit.json` بتاريخ 2026-12-07:
- واجهات BLS الخاصة بـ Employment Situation أعادت HTTP 403.
- مفتاح `FRED_API_KEY` موجود في بيئة التشغيل.
- مسار FRED البديل وصل إلى تقويم الإصدارات، لكنه رفض التحقق بسبب:
  `FRED release calendar lacks current/future coverage`.
- تقويم FRED قد لا يحتوي على موعد إصدار مستقبلي، حتى عندما يكون الإصدار الماضي قد نُشر ويمكن إثباته.

## ما الذي تغير؟

1. لم يعد وجود تاريخ إصدار مستقبلي شرطاً لقبول إصدار سابق.
2. يبقى تاريخ الإصدار مرفوضاً ما لم يطابق أحدث ALFRED vintage.
3. يستمر فحص مصدر الإصدار (BLS)، وبيانات السلسلة، وآخر فترة، وكامل نافذة الملاحظات بما فيها القيم التاريخية/المراجعات.
4. تمت معالجة اختلاف الوحدات في NFP: سلسلة FRED `PAYEMS` بوحدة آلاف الأشخاص، بينما BLS `CES0000000001` بوحدة الأشخاص. تتم المقارنة بعد تحويل قيمة FRED إلى وحدة BLS (×1000).
5. لا يتم اختراع تاريخ إصدار أو تجاوز التحقق. إذا لم يتطابق ALFRED أو قيم BLS/FRED، يبقى المؤشر `METADATA_UNVERIFIED` ويُمنع الدمج.

## الملفات

استبدل في جذر المستودع:
- `economic_bls_fred_metadata_v1.py`

واستبدل:
- `tests/test_economic_official_ingestion_v1.py`

لا تستبدل بقية ملفات المشروع.

## الاختبار المحلي

```bash
python -m py_compile economic_bls_fred_metadata_v1.py economic_official_sources_v1.py economic_official_ingestion_v1.py
python -m pytest -q tests/test_economic_official_ingestion_v1.py
```

النتيجة على نسخة المستودع التي أرسلتها:
`54 passed, 5 warnings`

التحذيرات الخمسة FutureWarning موجودة في أجزاء أخرى ولا تؤثر على نجاح الاختبارات.

## خطوات GitHub

1. ارفع الملفين أعلاه إلى الفرع `main`.
2. تأكد أن GitHub Secret باسم `FRED_API_KEY` موجود (لا ترسل قيمته في المحادثة).
3. شغّل workflow الخاص بالتدقيق أولاً أو شغّل:
   `python economic_official_ingestion_v1.py --mode audit`
4. راجع `audit.json` و`comparison.csv`. المطلوب أن تصبح مؤشرات BLS الثلاثة `VERIFIED`، مع تاريخ إصدار من FRED وALFRED يطابقان، لا تاريخاً تقديرياً.
5. فقط إذا نجح التدقيق لجميع المؤشرات الـ14، شغّل `merge`.

**مهم:** لم يتم إجراء اتصال حي بـ BLS أو FRED أثناء بناء هذا الإصلاح. الاختبارات تحاكي استجابات FRED/ALFRED؛ لذلك يجب أن يثبت تدقيق GitHub الحي نجاح التحقق قبل الدمج.
