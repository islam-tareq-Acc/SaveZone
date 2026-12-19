SaveZone 1.3.0 - تشغيل أول مرة على Windows + Brave

1. فك ضغط الملف كله في فولدر ثابت (مثلا C:\SaveZone)، مش من جوه الـ ZIP ومش Program Files.
2. دوس مرتين على launchers/windows/FIRST_RUN_Brave.cmd.
3. هيفتح Brave على brave://extensions وفولدر dist/extension. فعّل Developer mode ثم Load unpacked
   واختار فولدر dist/extension. دي خطوة يدوية لازم تتعمل مرة واحدة.
4. النافذة هتجهّز المحرك (أول مرة بس، محتاج إنترنت) وتظهر DONE. المحرك بيشتغل بعدها في الخلفية من غير نافذة وبيبدأ لوحده مع Windows، تقدر تقفلها.
5. حدّث صفحة YouTube وجرب الصوت.

المتطلبات اللي لازم تكون عندك:
- Windows 10/11 64-bit، ومتصفح Brave، وإنترنت.
- Python 64-bit إصدار 3.10 أو أحدث. لو مش موجود الملف هيفتحلك صفحة التنزيل،
  وفعّل Add python.exe to PATH أثناء التثبيت.

بعد كده: launchers/windows/START_SaveZone.cmd للتشغيل، launchers/windows/STOP_SaveZone.cmd للإيقاف (بيفرّغ قائمة التنزيلات المؤقتة
وملفات التنزيل غير المكتملة، مش الملفات الكاملة ولا الإعدادات). متحركش الفولدر بعد تركيب الإضافة.
launchers/windows/DIAGNOSE_Windows.cmd للفحص، launchers/windows/SAVEZONE_REPORT.cmd لتقرير txt تبعته لو فيه مشكلة (راجعه الأول).

الصوت في 1.1.0 بيشتغل من صفحة تابعة للإضافة نفسها عشان Brave ميمنعوش. لو ظهر طلب إذن
للشبكة المحلية، راجعه قبل ما توافق.

مهم: دي إضافة متصفح ومعاها محرك Python، مش EXE. اتجرب في Linux/Chrome بس. التشغيل على
Windows وBrave ويوتيوب حقيقي لسه محتاج تجربتك. متعطّلش برنامج الحماية.
الاسم والترخيص للمشروع الأصلي محفوظين. التفاصيل في WINDOWS_CHANGES.md.

الجديد في 1.2.0:
- زر "Browse" في Save Location لاختيار مجلد التحميل بالماوس (لو النافذة اتفتحت ورا المتصفح دوس عليها من شريط المهام).
- حفظ ترجمة SRT مع التحميل (من الإعدادات) + زر CC لعرض الترجمة أثناء التشغيل.
- مؤقت نوم في المشغل: 15 إلى 120 دقيقة أو نهاية الفيديو.

الجديد في 1.3.0:
- التجهيز (مرة): launchers/windows/FIRST_RUN_Brave.cmd. التشغيل في الخلفية من غير نافذة: launchers/windows/START_SaveZone.cmd.
- لو المحرك وقف، الإضافة بتشغّله لوحدها (عند فتح المتصفح أو فتح الإضافة).
- الإيقاف: launchers/windows/STOP_SaveZone.cmd (الإضافة ممكن تشغّله تاني لما تحتاجه).
- منع التشغيل التلقائي كليًا: launchers/windows/DISABLE_AutoStart_Completely.cmd.
- اختياري: launchers/windows/ENABLE_StartAtLogin.cmd يشغّله مع Windows، و launchers/windows/DISABLE_StartAtLogin.cmd يلغي ده فقط.
- launchers/windows/START_Visible_Debug.cmd: تشغيل في نافذة ظاهرة للتشخيص فقط.
- لو كنت محمّل نسخة قديمة من الإضافة: احذفها من brave://extensions ثم Load unpacked لفولدر dist/extension الجديد (رقم الإضافة الثابت اتغيّر).
