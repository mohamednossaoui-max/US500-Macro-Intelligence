2026-12-20 (2): INITIAL_JOBLESS_CLAIMS — DOL يحجب كل مساراته (dol.gov/ui/data.pdf و claims_arch.asp و ملف الإصدار 121726.pdf) بـ 403.

ملف جديد في الجذر: economic_claims_fred_v1.py  (استبدل الباقي في أماكنه، والاختبار داخل tests/ فقط).

المسار الأخير (بعد فشل كل مسارات DOL المباشرة فقط): FRED/ALFRED للسلسلة ICSA (مصدرها U.S. Employment and Training Administration).
يُقبل فقط إذا:
  - هوية السلسلة والإصدار والمصدر مطابقة تمامًا (Initial Claims / Unemployment Insurance Weekly Claims Report / ETA).
  - آخر vintage في ALFRED = تاريخ الإصدار المجدول (الخميس 8:30 ET معدّلًا بالعطل الفيدرالية).
  - تحديث السلسلة في يوم الإصدار وليس في المستقبل.
  - أحدث أسبوع = السبت قبل الإصدار بخمسة أيام، والأسبوع السابق موجود.
تُوسَم الصفوف بوضوح: metadata_provider=FRED_ALFRED و source تذكر أنها إعادة نشر من FRED وسبب الحجب في source_alternate_reason.
يتطلب FRED_API_KEY (موجود عندك لمسار BLS).
