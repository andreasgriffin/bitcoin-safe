#
# Bitcoin-Safe
# Copyright (C) 2027 Andreas Griffin
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of version 3 of the GNU General Public License as
# published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see https://www.gnu.org/licenses/gpl-3.0.html
#
# The above copyright notice and this permission notice shall be
# included in all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
# EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
# MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
# NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS
# BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN
# ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
# CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#

"""AppStream store descriptions, grouped by application locale."""

STORE_DESCRIPTIONS: dict[str, tuple[str, ...]] = {
    "ar_AE": (
        "إعداد المحافظ أحادية التوقيع ومتعددة التوقيعات خطوة بخطوة",
        "دعم أجهزة التوقيع الرئيسية (QR وUSB وبطاقة SD)",
        "مزامنة خاصة باستخدام مرشحات الكتل المدمجة أو خوادم Electrum",
        "مزامنة مشفرة بين الأجهزة",
        "التعاون على توقيع المعاملات متعددة التوقيعات عبر دردشة مشفرة",
    ),
    "bn_BD": (
        "ধাপে ধাপে একক ও মাল্টিসিগ ওয়ালেট সেটআপ",
        "প্রধান হার্ডওয়্যার সাইনারগুলোর সমর্থন (QR, USB, SD কার্ড)",
        "কমপ্যাক্ট ব্লক ফিল্টার বা Electrum সার্ভারের মাধ্যমে ব্যক্তিগত সিঙ্ক",
        "এনক্রিপ্ট করা একাধিক ডিভাইসের সিঙ্ক",
        "এনক্রিপ্ট করা চ্যাটের মাধ্যমে মাল্টিসিগ স্বাক্ষরে সহযোগিতা",
    ),
    "ca_ES": (
        "Configuració pas a pas de carteres d'una signatura i multifirma",
        "Compatible amb els principals dispositius de signatura (QR, USB, targeta SD)",
        "Sincronització privada amb filtres de blocs compactes o servidors Electrum",
        "Sincronització xifrada entre dispositius",
        "Col·laboració en signatures multifirma mitjançant xat xifrat",
    ),
    "de_DE": (
        "Schrittweise Einrichtung von Single-Signature- und Multisignatur-Wallets",
        "Unterstützung für alle wichtigen Hardware-Signer (QR, USB, SD-Karte)",
        "Private Synchronisierung über Compact Block Filters oder Electrum-Server",
        "Verschlüsselte Synchronisierung zwischen Geräten",
        "Gemeinsames Signieren von Multisignatur-Transaktionen über verschlüsselten Chat",
    ),
    "es_ES": (
        "Configuración paso a paso de monederos de firma única y multifirma",
        "Compatible con los principales dispositivos de firma (QR, USB, tarjeta SD)",
        "Sincronización privada mediante filtros compactos de bloques o servidores Electrum",
        "Sincronización cifrada entre dispositivos",
        "Colaboración en la firma multifirma mediante chat cifrado",
    ),
    "fa_IR": (
        "راه‌اندازی گام‌به‌گام کیف پول تک‌امضایی و چندامضایی",
        "پشتیبانی از دستگاه‌های امضای سخت‌افزاری اصلی (QR، USB و کارت SD)",
        "همگام‌سازی خصوصی با فیلترهای فشرده بلوک یا سرورهای Electrum",
        "همگام‌سازی رمزگذاری‌شده بین دستگاه‌ها",
        "همکاری در امضای چندامضایی از طریق گفت‌وگوی رمزگذاری‌شده",
    ),
    "fr_FR": (
        "Configuration pas à pas de portefeuilles à signature unique et multisignature",
        "Prise en charge des principaux appareils de signature (QR, USB, carte SD)",
        "Synchronisation privée via des filtres compacts de blocs ou des serveurs Electrum",
        "Synchronisation chiffrée entre appareils",
        "Signature multisignature collaborative via une messagerie chiffrée",
    ),
    "hi_IN": (
        "सिंगल-सिग और मल्टीसिग वॉलेट का चरण-दर-चरण सेटअप",
        "प्रमुख हार्डवेयर साइनर का समर्थन (QR, USB, SD कार्ड)",
        "कॉम्पैक्ट ब्लॉक फ़िल्टर या Electrum सर्वर से निजी सिंक",
        "डिवाइसों के बीच एन्क्रिप्टेड सिंक",
        "एन्क्रिप्टेड चैट के ज़रिए मल्टीसिग हस्ताक्षर में सहयोग",
    ),
    "id_ID": (
        "Penyiapan dompet tanda tangan tunggal dan multisig langkah demi langkah",
        "Mendukung perangkat penanda tangan keras utama (QR, USB, kartu SD)",
        "Sinkronisasi privat melalui filter blok ringkas atau server Electrum",
        "Sinkronisasi terenkripsi antarperangkat",
        "Kolaborasi penandatanganan multisig melalui obrolan terenkripsi",
    ),
    "it_IT": (
        "Configurazione guidata di portafogli a firma singola e multifirma",
        "Supporto per i principali dispositivi di firma hardware (QR, USB, scheda SD)",
        "Sincronizzazione privata tramite filtri compatti dei blocchi o server Electrum",
        "Sincronizzazione crittografata tra dispositivi",
        "Firma multifirma collaborativa tramite chat crittografata",
    ),
    "ja_JP": (
        "シングルシグとマルチシグのウォレットを手順に沿って設定",
        "主要なハードウェア署名デバイスに対応（QR、USB、SDカード）",
        "コンパクトブロックフィルターまたはElectrumサーバーによるプライベートな同期",
        "デバイス間の暗号化された同期",
        "暗号化チャットを使ったマルチシグ署名の共同作業",
    ),
    "ko_KR": (
        "단일 서명 및 다중 서명 지갑 단계별 설정",
        "주요 하드웨어 서명 장치 지원 (QR, USB, SD 카드)",
        "컴팩트 블록 필터 또는 Electrum 서버를 통한 비공개 동기화",
        "기기 간 암호화된 동기화",
        "암호화된 채팅을 통한 다중 서명 협업",
    ),
    "my_MM": (
        "တစ်ဦးတည်းလက်မှတ်နှင့် လက်မှတ်မျိုးစုံ ပိုက်ဆံအိတ်များကို အဆင့်ဆင့်ပြင်ဆင်ခြင်း",
        "အဓိက ဟာ့ဒ်ဝဲလက်မှတ်ထိုးကိရိယာများကို ပံ့ပိုးခြင်း (QR၊ USB၊ SD ကတ်)",
        "Compact Block Filter သို့မဟုတ် Electrum ဆာဗာများဖြင့် သီးသန့်ထပ်တူပြုခြင်း",
        "စက်ပစ္စည်းများအကြား စာဝှက်ထားသော ထပ်တူပြုခြင်း",
        "စာဝှက်ထားသော ချတ်မှတစ်ဆင့် လက်မှတ်မျိုးစုံထိုးရာတွင် ပူးပေါင်းဆောင်ရွက်ခြင်း",
    ),
    "pl_PL": (
        "Konfiguracja portfeli z jednym podpisem i multisig krok po kroku",
        "Obsługa głównych urządzeń do podpisywania (QR, USB, karta SD)",
        "Prywatna synchronizacja przez kompaktowe filtry bloków lub serwery Electrum",
        "Szyfrowana synchronizacja między urządzeniami",
        "Wspólne podpisywanie multisig przez szyfrowany czat",
    ),
    "pt_BR": (
        "Configuração passo a passo de carteiras de assinatura única e multisig",
        "Suporte aos principais dispositivos de assinatura (QR, USB, cartão SD)",
        "Sincronização privada por filtros compactos de blocos ou servidores Electrum",
        "Sincronização criptografada entre dispositivos",
        "Assinatura multisig colaborativa por chat criptografado",
    ),
    "pt_PT": (
        "Configuração passo a passo de carteiras de assinatura única e multifirma",
        "Suporte para os principais dispositivos de assinatura (QR, USB, cartão SD)",
        "Sincronização privada através de filtros compactos de blocos ou servidores Electrum",
        "Sincronização cifrada entre dispositivos",
        "Assinatura multifirma colaborativa através de conversas cifradas",
    ),
    "ru_RU": (
        "Пошаговая настройка кошельков с одной подписью и мультиподписью",
        "Поддержка основных аппаратных устройств подписи (QR, USB, карта SD)",
        "Приватная синхронизация через компактные фильтры блоков или серверы Electrum",
        "Зашифрованная синхронизация между устройствами",
        "Совместное подписание транзакций с мультиподписью через зашифрованный чат",
    ),
    "sv_SE": (
        "Stegvis installation av plånböcker med enkel signatur och multisignatur",
        "Stöd för de viktigaste hårdvarusignerarna (QR, USB, SD-kort)",
        "Privat synkronisering via kompakta blockfilter eller Electrum-servrar",
        "Krypterad synkronisering mellan enheter",
        "Samarbete kring multisignaturer via krypterad chatt",
    ),
    "ta_IN": (
        "ஒற்றைக் கையொப்பம் மற்றும் பல கையொப்ப வாலட்களைப் படிப்படியாக அமைத்தல்",
        "முக்கிய வன்பொருள் கையொப்பச் சாதனங்களுக்கான ஆதரவு (QR, USB, SD அட்டை)",
        "காம்பாக்ட் பிளாக் வடிகட்டிகள் அல்லது Electrum சேவையகங்கள் மூலம் தனிப்பட்ட ஒத்திசைவு",
        "சாதனங்களுக்கிடையே மறைகுறியாக்கப்பட்ட ஒத்திசைவு",
        "மறைகுறியாக்கப்பட்ட அரட்டை மூலம் பல கையொப்ப ஒத்துழைப்பு",
    ),
    "th_TH": (
        "ตั้งค่ากระเป๋าแบบลายเซ็นเดียวและหลายลายเซ็นทีละขั้นตอน",
        "รองรับอุปกรณ์ลงนามฮาร์ดแวร์หลัก (QR, USB, การ์ด SD)",
        "ซิงค์แบบส่วนตัวผ่านตัวกรองบล็อกแบบย่อหรือเซิร์ฟเวอร์ Electrum",
        "ซิงค์ระหว่างอุปกรณ์แบบเข้ารหัส",
        "ร่วมกันลงนามหลายลายเซ็นผ่านแชตที่เข้ารหัส",
    ),
    "tr_TR": (
        "Tek imzalı ve çoklu imzalı cüzdanları adım adım kurma",
        "Başlıca donanım imzalama cihazları için destek (QR, USB, SD kart)",
        "Kompakt blok filtreleri veya Electrum sunucuları üzerinden özel senkronizasyon",
        "Cihazlar arasında şifreli senkronizasyon",
        "Şifreli sohbet üzerinden çoklu imza iş birliği",
    ),
    "uk_UA": (
        "Покрокове налаштування гаманців з одним підписом і мультипідписом",
        "Підтримка основних апаратних пристроїв підпису (QR, USB, SD-картка)",
        "Приватна синхронізація через компактні фільтри блоків або сервери Electrum",
        "Зашифрована синхронізація між пристроями",
        "Спільне підписання транзакцій з мультипідписом через зашифрований чат",
    ),
    "vi_VN": (
        "Thiết lập ví đơn chữ ký và đa chữ ký từng bước",
        "Hỗ trợ các thiết bị ký phần cứng chính (QR, USB, thẻ SD)",
        "Đồng bộ riêng tư qua bộ lọc khối gọn hoặc máy chủ Electrum",
        "Đồng bộ mã hóa giữa các thiết bị",
        "Cộng tác ký đa chữ ký qua trò chuyện mã hóa",
    ),
    "zh_CN": (
        "分步设置单签名和多签名钱包",
        "支持主流硬件签名设备（二维码、USB、SD卡）",
        "通过紧凑区块过滤器或 Electrum 服务器进行隐私同步",
        "设备间加密同步",
        "通过加密聊天协作完成多签名签署",
    ),
}
