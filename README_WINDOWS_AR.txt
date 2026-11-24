لو بتحدّث من 1.0.1، ابدأ بملف UPDATE_1.0.2_AR.txt.

SaveZone 1.0.2 - نسخة المشروع المجهزة لويندوز

افتح START_HERE_AR.html لشرح كامل بالخطوات.

تشغيل أول مرة:
1. فك ضغط المشروع بالكامل في فولدر عادي ثابت، مش داخل Program Files.
2. يلزم Windows 10/11 وPython 64-bit بإصدار 3.10 أو أحدث، ويفضل 3.12.
   لو Python مش موجود نزّله من https://www.python.org/ وفعّل PATH أو Python Launcher.
3. شغّل SETUP_Windows.cmd وانتظر SETUP COMPLETE. محتاج إنترنت أول مرة.
4. افتح chrome://extensions أو edge://extensions أو brave://extensions، وفعل Developer mode.
   اختار Load unpacked وحدد فولدر extension داخل المشروع، مش الفولدر الكبير.
5. شغّل START_SaveZone.cmd وانتظر READY، وسيب النافذة مفتوحة.
6. افتح فيديو YouTube واعمل تحديث للصفحة وجرب الإضافة.

بعد كده: START للتشغيل وSTOP_SaveZone.cmd للإيقاف.
DIAGNOSE_Windows.cmd للفحص، وENABLE_StartAtLogin.cmd اختياري للتشغيل مع دخول ويندوز.
DISABLE_StartAtLogin.cmd يلغي التشغيل التلقائي بدون حذف ملفاتك.

لو فيه مشكلة ابعت نص رسالة الخطأ. متعطّلش برنامج الحماية.
السجلات داخل %LOCALAPPDATA%\SaveZone.
المحرك محلي على http://127.0.0.1:18743/ping. لا تفتح البورت على الإنترنت.

مهم: دي إضافة متصفح ومعاها محرك Python، مش برنامج EXE مستقل.
اتجرب المحرك والاختبارات في Linux، واتراجعت صياغة PowerShell وواجهة Chromium.
التشغيل الفعلي على جهاز Windows وتنزيل/تشغيل فيديوهات YouTube لسه محتاجين تجربتهم على جهازك.
قوائم الانتظار وسجل التنزيلات داخل المحرك مش محفوظين بعد إيقافه أو إعادة تشغيله.
متعملش STOP وإنت بتنزل ملف محتاجه قبل ما تستنى التحميل يخلص.

الاسم والترخيص وحقوق المشروع الأصلي محفوظة. تفاصيل التغييرات في WINDOWS_CHANGES.md.
