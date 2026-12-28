2026-12-28 — فشل 3 اختبارات بعد تعافي Market Breadth

الاختبارات كانت تثبّت حالة Breadth القديمة (آخر تاريخ 2026-08-18 والحالة STALE).
بعد إصلاح ملف العضوية صارت Breadth تصل إلى 2026-12-21 بحالة AGING (عمر 4 أيام)، فسقطت الاختبارات الثلاثة:
  test_current_published_quality_is_not_silently_promoted
  test_breadth_freshness_is_measured_against_context_date
  test_breadth_remains_pit_limited_and_excluded

استُبدلت بقواعد ثابتة: العمر والحالة مطابقان لمصنّف الحداثة (classify_freshness) لأي تاريخ منشور،
و Breadth تبقى PIT_LIMITED وغير مؤهلة للقرار ومستبعدة من التركيب.
ضع الملفين داخل tests/ (استبدال). ملف test_research_context_quality_ui.py يتضمن أيضًا تعديل الأمس (قبول UNKNOWN لحالة Fed المغلقة).
