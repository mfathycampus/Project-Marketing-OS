# نقل Marketing OS إلى سيرفر مجاني دائم (Oracle Cloud)

بعد هذا الدليل يعمل النظام على سيرفر في السحابة **24 ساعة**: النشر والجدولة وجلب النتائج تستمر وجهازك مغلق،
وتفتح الواجهة من أي جهاز أو جوال على رابط ثابت مثل `https://marketing-os.duckdns.org` (محمي بكلمة المرور).

**المدة:** 30–45 دقيقة أول مرة. **التكلفة:** صفر داخل حدود Oracle المجانية (2 معالج ARM، 12 جيجابايت ذاكرة، 200 جيجابايت تخزين).

---

## 1) إنشاء حساب Oracle Cloud
1. افتح https://www.oracle.com/cloud/free/ ← **Start for free**.
2. **Home Region (منطقة الحساب):** اختر الأقرب: **Saudi Arabia West (Jeddah)** أو **UAE East (Dubai)**.
   ⚠️ لا يمكن تغييرها لاحقًا، والموارد المجانية في هذه المنطقة فقط.
3. أدخل البطاقة للتحقق (لا يُخصم شيء داخل الحدود المجانية).

## 2) إنشاء السيرفر
**Menu ← Compute ← Instances ← Create instance**
- **Name:** `marketing-os`
- **Image:** `Canonical Ubuntu 24.04` (أو 22.04) — اضغط *Change image*.
- **Shape:** *Change shape* ← **Ampere** ← `VM.Standard.A1.Flex` ← **2 OCPUs** و **12 GB** ذاكرة.
- **Networking:** اترك *Create new virtual cloud network* و *public subnet*، وتأكد أن **Assign a public IPv4 address** مفعّل.
- **SSH keys:** اختر **Generate a key pair for me** ← **Save private key** (مهم جدًا: لا يظهر مرة أخرى).
  احفظ الملف باسم: `C:\Users\<اسمك>\.ssh\oracle-marketing-os.key` (أنشئ مجلد `.ssh` إن لم يوجد).
- **Boot volume:** فعّل *Specify a custom boot volume size* واكتب **100** GB (داخل الـ 200 المجانية).
- **Create**. بعد دقيقة يظهر **Public IP address** — انسخه (مثال `129.159.10.20`).

> رسالة **Out of capacity**؟ هذا شائع في الأجهزة المجانية. جرّب Availability Domain آخر في نفس الصفحة،
> أو أعد المحاولة بعد ساعات (الفجر غالبًا أسهل).

## 3) فتح المنفذين 80 و443 (للموقع وشهادة HTTPS)
**Instance ← Subnet (الرابط تحت Primary VNIC) ← Security ← Default Security List ← Add Ingress Rules**
أضف قاعدتين:

| Source CIDR | IP Protocol | Destination Port |
|---|---|---|
| `0.0.0.0/0` | TCP | `80` |
| `0.0.0.0/0` | TCP | `443` |

(جدار الحماية داخل السيرفر نفسه يفتحه سكربت التثبيت تلقائيًا.)

## 4) رابط ثابت مجاني من DuckDNS
1. افتح https://www.duckdns.org وسجّل الدخول (Google أو GitHub).
2. اكتب اسمًا فرعيًا مثل `marketing-os` ← **add domain**، وضع في خانة *current ip* عنوان السيرفر.
3. انسخ **token** من أعلى الصفحة.

الرابط سيكون `https://marketing-os.duckdns.org`. (لاحقًا يمكنك استخدام دومين خاص بك بنفس الطريقة: وجّه سجل A إلى IP السيرفر واستخدم اسمه بدل DuckDNS.)

## 5) النقل من جهازك (أمر واحد)
1. تأكد أن كل تعديلاتك محفوظة في git (commit)، وأنك على الفرع الذي تريد تشغيله (عادة `main` بعد دمج آخر PR).
2. **أغلق** نافذة Marketing OS على جهازك (حتى تُنسخ قاعدة البيانات كاملة).
3. في مجلد المشروع شغّل:
   ```
   deploy\upload-to-server.bat first 129.159.10.20 -Domain marketing-os.duckdns.org -DuckDnsToken الرمز
   ```
   يرفع السكربت الكود + قاعدة البيانات + مكتبة الوسائط والتصاميم والفيديوهات + ملف `.env`، ثم يثبّت كل شيء
   على السيرفر (5–10 دقائق أول مرة) ويشغّله كخدمة تعيد تشغيل نفسها تلقائيًا، مع HTTPS ونسخ احتياطي يومي.
4. في النهاية يكتب الرابط، واسم الدخول. إن لم تكن قد وضعت `APP_PASSWORD` في `.env` يولّد كلمة مرور **ويعرضها مرة واحدة** — احفظها.

> بعد النقل يضع السكربت `WORKER_ENABLED=false` في `.env` على جهازك، حتى لا ينشر الجهاز والسيرفر نفس المنشور مرتين.
> يمكنك تشغيل الواجهة على جهازك للاطلاع فقط؛ العمل الحقيقي صار على السيرفر.

## 6) بعد النقل: حدّث روابط الربط في Meta وLinkedIn
السكربت ضبط الروابط داخل النظام تلقائيًا؛ بقي إخبار المنصات بها:
- **Meta** (developers.facebook.com ← تطبيقك ← Facebook Login ← Settings):
  أضف في *Valid OAuth Redirect URIs*: `https://marketing-os.duckdns.org/api/v1/meta/callback`
  وفي *App settings ← Basic ← App domains*: `marketing-os.duckdns.org`
- **LinkedIn** (linkedin.com/developers ← تطبيقك ← Auth): أضف في *Authorized redirect URLs*:
  `https://marketing-os.duckdns.org/api/v1/linkedin/callback`
- **Canva** (إن كنت تستخدمه): `https://marketing-os.duckdns.org/api/v1/canva/callback`

الحسابات المربوطة سابقًا تبقى تعمل (التوكنات مشفّرة بنفس `ENCRYPTION_KEY` الذي انتقل مع `.env`).
سكربتات النفق القديمة (`start_tunnel.bat` و`set_public_url.bat`) حُذفت من المستودع؛ السيرفر هو الرابط العام الوحيد.

**تحقق:** افتح `https://marketing-os.duckdns.org/health/ready` — يجب أن يظهر `"status": "ok"` لكل العمّال.

## 7) التحديثات لاحقًا
بعد دمج أي طلب دمج في GitHub: **اضغط مرتين على `UPDATE-SERVER.bat`** في مجلد المشروع. هو يقوم بكل شيء:
1. يتأكد أنه لا توجد تعديلات محلية ستضيع.
2. ينتقل إلى `main` ويجلب آخر نسخة مدموجة من GitHub.
3. يرفعها للسيرفر (نسخة احتياطية أولًا، والبيانات لا تُمس) ويعيد التشغيل.
4. يتأكد أن الموقع صار يعمل بنفس النسخة (`/health` يعرض رقمها)، ثم يفتح الموقع.

عنوان السيرفر الافتراضي `150.230.243.208`؛ لتغييره اكتب العنوان الجديد في ملف `deploy\server.txt`.

الطريقة اليدوية القديمة ما زالت تعمل: `deploy\upload-to-server.bat update <IP>` (ترفع الفرع المفتوح حاليًا كما هو).

### خدمتان على السيرفر
- `marketing-os`: الموقع والـAPI فقط.
- `marketing-os-worker`: كل الأعمال الخلفية (التصاميم، النشر، النتائج، الحملات، الطيار الآلي، فيديوهات الاستوديو)، بحد أقصى 8 جيجابايت ذاكرة.

رسم فيديو ثقيل لا يبطئ الموقع، وتوقف إحداهما لا يوقف الأخرى، وsystemd يعيد تشغيل أي منهما تلقائيًا. التحديث يرتّب إيقافهما وتشغيلهما بنفسه.
`/health/ready` يقرأ نبض العمّال من قاعدة البيانات ويظهر فيه `"mode": "external"`.

| الغرض | الأمر |
|---|---|
| سجل العمّال | `sudo journalctl -u marketing-os-worker -f` |
| إعادة تشغيل العمّال فقط | `sudo systemctl restart marketing-os-worker` |

## 8) لا تدع Oracle يسترجع السيرفر
Oracle قد يسترجع الأجهزة المجانية **الخاملة** (استخدام المعالج والشبكة والذاكرة أقل من 20% لمدة 7 أيام)، ونظامنا هادئ أغلب الوقت.
الحل الذي يعتمده كثير من المستخدمين: **ترقية الحساب إلى Pay As You Go** (Billing ← Upgrade). يبقى مجانيًا ما دمت داخل
الحدود المجانية، والأجهزة لا تُسترجع. احتياطًا: **Billing ← Budgets ← Create Budget** بمبلغ 1 دولار مع تنبيه بالبريد.

## 9) النسخ الاحتياطي والاستعادة
- كل يوم 03:30: نسخة من قاعدة البيانات (تُحفظ 14 يومًا) و`.env`. ليلة كل أحد: نسخة من الوسائط والتصاميم والفيديوهات.
- قبل كل تحديث: نسخة سريعة من قاعدة البيانات والإعدادات فقط، حتى لا يتوقف الموقع طويلًا (التحديث لا يغيّر ملفات الوسائط).
- الرفع إلى المكان الخارجي له حد أقصى للوقت (دقيقتان أثناء التحديث، و30 دقيقة ليلًا). لو تعذّر يبقى النسخ المحلي سليمًا ويظهر تحذير، ولا يتوقف التحديث.
- المكان: `/var/backups/marketing-os` على السيرفر.
- **نسخة خارج السيرفر (ضرورية):** النسخ على نفس السيرفر تضيع معه. شغّل مرة واحدة على السيرفر:
  ```
  sudo /opt/marketing-os/deploy/offsite-setup.sh
  ```
  يثبّت rclone ويربطه بمكان تخزين (Google Drive أسهلها)، وينشئ كلمة سر للتشفير، ثم يأخذ أول نسخة.
  - كل نسخة يومية تُشفَّر (gpg AES256) ثم تُرفع، وتُحذف النسخ الخارجية الأقدم من 30 يومًا.
  - **احفظ كلمة السر التي يطبعها في مدير كلمات المرور**؛ بدونها لا يمكن فتح النسخ.
  - ربط Google Drive من سيرفر بلا متصفح: عند سؤال `Use web browser to automatically authenticate?` اختر `n`،
    ثم نزّل rclone على جهازك من rclone.org/downloads وشغّل الأمر `rclone authorize "drive" ...` الذي يظهر لك، والصق الناتج في السيرفر.
  - اختياري: رابط Healthchecks.io (مجاني) ليصلك بريد لو لم تحدث النسخة اليومية.
  - **مفتاح Google خاص بك (يُنصح به):** rclone يستخدم افتراضيًا مفتاحًا مشتركًا بين كل مستخدميه، فيظهر أحيانًا خطأ
    `Quota exceeded` (403) ويفشل الرفع. الحل مرة واحدة (حوالي 10 دقائق): اتبع https://rclone.org/drive/#making-your-own-client-id
    لإنشاء Client ID وClient Secret، ثم على السيرفر: `sudo rclone config` ← `e` (تعديل) ← `gdrive` ← الصق القيمتين ← أكمل بنفس خطوات الربط.
  - الإعدادات في `/etc/marketing-os/backup.env`.
- **تجربة الاستعادة شهريًا** (تثبت أن النسخ صالحة فعلًا):
  ```
  sudo /opt/marketing-os/deploy/restore.sh latest                     # أحدث نسخة على السيرفر
  sudo /opt/marketing-os/deploy/restore.sh offsite-latest --with-media # أحدث نسخة خارجية + الوسائط
  ```
  القاعدة الحالية تُحفظ قبل الاستبدال باسم `marketing.db.before-restore-...`.
- **احفظ أيضًا `ENCRYPTION_KEY`** من `/opt/marketing-os/.env` في مدير كلمات المرور: بدونه لا تعمل توكنات الحسابات المربوطة بعد الاستعادة.
- **تنزيل نسخة إلى جهازك** (يُنصح بها شهريًا):
  ```
  scp -i %USERPROFILE%\.ssh\oracle-marketing-os.key -r ubuntu@129.159.10.20:/var/backups/marketing-os/db .
  ```
  (لو رفض: شغّل على السيرفر أولًا `sudo chmod -R a+rX /var/backups/marketing-os/db`.)
- **الاستعادة** (على السيرفر):
  ```
  sudo systemctl stop marketing-os
  sudo cp /opt/marketing-os/backend/marketing.db /opt/marketing-os/backend/marketing.db.broken
  sudo sh -c 'gunzip -c /var/backups/marketing-os/db/marketing-daily-YYYYMMDD-HHMMSS.db.gz > /opt/marketing-os/backend/marketing.db'
  sudo rm -f /opt/marketing-os/backend/marketing.db-wal /opt/marketing-os/backend/marketing.db-shm
  sudo chown mos:mos /opt/marketing-os/backend/marketing.db
  sudo systemctl start marketing-os
  ```

## 10) أوامر مفيدة (بعد الدخول: `ssh -i %USERPROFILE%\.ssh\oracle-marketing-os.key ubuntu@IP`)
| الغرض | الأمر |
|---|---|
| السجل المباشر | `sudo journalctl -u marketing-os -f` |
| إعادة التشغيل | `sudo systemctl restart marketing-os` |
| الحالة | `systemctl status marketing-os` |
| تعديل الإعدادات | `sudo nano /opt/marketing-os/.env` ثم إعادة التشغيل |
| نسخة احتياطية الآن | `sudo /opt/marketing-os/deploy/backup.sh daily` |

## حل المشكلات
- **الرابط لا يفتح / لا توجد شهادة HTTPS:** تأكد من قاعدتي 80 و443 (الخطوة 3)، وأن DuckDNS يشير إلى IP السيرفر
  (`nslookup marketing-os.duckdns.org`). ثم: `sudo journalctl -u caddy -n 50`.
- **`UNPROTECTED PRIVATE KEY FILE` أو `Permission denied (publickey)`:** تأكد من مسار المفتاح؛ السكربت يصلح صلاحيات الملف تلقائيًا.
  المستخدم في صور Ubuntu هو `ubuntu`.
- **`Marketing OS is still running on this PC`:** أغلق نافذة الخادم على جهازك ثم أعد الأمر.
- **فشل التثبيت:** الرسالة تُظهر السطر الذي فشل. أعد تشغيل نفس الأمر بعد الإصلاح؛ السكربت آمن للتكرار.
