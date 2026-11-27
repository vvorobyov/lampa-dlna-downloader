(function () {
  'use strict';

  if (window.lnd_plugin_ready) return;
  window.lnd_plugin_ready = true;

  // Filled in by the download service when it serves this file.
  var SERVER = "__LND_SERVER__";
  var TOKEN = "__LND_TOKEN__";
  var LAMPAC = "__LND_LAMPAC__";

  var REQUEST_TIMEOUT_MS = 5000;
  var SEASON_WAIT_MS = 3000;

  // Every text of the plugin and of the service's messages (err_<code>), in the languages
  // Lampa offers. Registered with Lampa.Lang as lnd_<key>; Russian is also the fallback.
  var L10N = {
    watch: { ru: "Смотреть", en: "Watch", uk: "Дивитися", be: "Глядзець", zh: "观看", pt: "Assistir", bg: "Гледай", he: "צפייה", cs: "Přehrát", ro: "Vizionează", fr: "Regarder", pl: "Oglądaj", es: "Ver" },
    download: { ru: "Скачать в DLNA", en: "Download to DLNA", uk: "Завантажити в DLNA", be: "Спампаваць у DLNA", zh: "下载到 DLNA", pt: "Baixar para DLNA", bg: "Изтегли в DLNA", he: "הורדה ל-DLNA", cs: "Stáhnout do DLNA", ro: "Descarcă în DLNA", fr: "Télécharger vers DLNA", pl: "Pobierz do DLNA", es: "Descargar a DLNA" },
    sent: { ru: "Отправлено в DLNA", en: "Sent to DLNA", uk: "Надіслано в DLNA", be: "Адпраўлена ў DLNA", zh: "已发送到 DLNA", pt: "Enviado para DLNA", bg: "Изпратено в DLNA", he: "נשלח ל-DLNA", cs: "Odesláno do DLNA", ro: "Trimis în DLNA", fr: "Envoyé vers DLNA", pl: "Wysłano do DLNA", es: "Enviado a DLNA" },
    exists: { ru: "Уже качается в DLNA", en: "Already downloading to DLNA", uk: "Вже завантажується в DLNA", be: "Ужо спампоўваецца ў DLNA", zh: "已在下载到 DLNA", pt: "Já está sendo baixado para DLNA", bg: "Вече се изтегля в DLNA", he: "כבר בהורדה ל-DLNA", cs: "Už se stahuje do DLNA", ro: "Se descarcă deja în DLNA", fr: "Déjà en téléchargement vers DLNA", pl: "Już pobierane do DLNA", es: "Ya se está descargando a DLNA" },
    bad_token: { ru: "Неверный токен API — переустановите плагин или проверьте API_TOKEN на сервере", en: "Wrong API token — reinstall the plugin or check API_TOKEN on the server", uk: "Невірний токен API — перевстановіть плагін або перевірте API_TOKEN на сервері", be: "Няправільны токен API — пераўсталюйце плагін або праверце API_TOKEN на серверы", zh: "API 令牌错误 — 请重新安装插件或检查服务器上的 API_TOKEN", pt: "Token de API inválido — reinstale o plugin ou verifique API_TOKEN no servidor", bg: "Грешен API токен — преинсталирайте плъгина или проверете API_TOKEN на сървъра", he: "אסימון API שגוי — התקינו מחדש את התוסף או בדקו את API_TOKEN בשרת", cs: "Neplatný token API — přeinstalujte plugin nebo zkontrolujte API_TOKEN na serveru", ro: "Token API greșit — reinstalați pluginul sau verificați API_TOKEN pe server", fr: "Jeton API incorrect — réinstallez le plugin ou vérifiez API_TOKEN sur le serveur", pl: "Nieprawidłowy token API — zainstaluj ponownie wtyczkę lub sprawdź API_TOKEN na serwerze", es: "Token de API incorrecto — reinstala el plugin o revisa API_TOKEN en el servidor" },
    unreachable: { ru: "DLNA-сервер недоступен", en: "DLNA server unavailable", uk: "DLNA-сервер недоступний", be: "DLNA-сервер недаступны", zh: "DLNA 服务器不可用", pt: "Servidor DLNA indisponível", bg: "DLNA сървърът е недостъпен", he: "שרת ה-DLNA אינו זמין", cs: "Server DLNA není dostupný", ro: "Serverul DLNA nu este disponibil", fr: "Serveur DLNA indisponible", pl: "Serwer DLNA jest niedostępny", es: "Servidor DLNA no disponible" },
    server_error: { ru: "Ошибка DLNA-сервера: {status}", en: "DLNA server error: {status}", uk: "Помилка DLNA-сервера: {status}", be: "Памылка DLNA-сервера: {status}", zh: "DLNA 服务器错误：{status}", pt: "Erro do servidor DLNA: {status}", bg: "Грешка на DLNA сървъра: {status}", he: "שגיאת שרת DLNA: {status}", cs: "Chyba serveru DLNA: {status}", ro: "Eroare server DLNA: {status}", fr: "Erreur du serveur DLNA : {status}", pl: "Błąd serwera DLNA: {status}", es: "Error del servidor DLNA: {status}" },
    no_title: { ru: "Не удалось определить название фильма", en: "Could not determine the title", uk: "Не вдалося визначити назву фільму", be: "Не ўдалося вызначыць назву фільма", zh: "无法确定影片名称", pt: "Não foi possível identificar o título", bg: "Неуспешно определяне на заглавието", he: "לא ניתן לזהות את שם הסרט", cs: "Nepodařilo se zjistit název", ro: "Titlul nu a putut fi determinat", fr: "Impossible de déterminer le titre", pl: "Nie udało się ustalić tytułu", es: "No se pudo determinar el título" },
    screen_title: { ru: "Загрузки", en: "Downloads", uk: "Завантаження", be: "Загрузкі", zh: "下载", pt: "Downloads", bg: "Изтегляния", he: "הורדות", cs: "Stahování", ro: "Descărcări", fr: "Téléchargements", pl: "Pobrane", es: "Descargas" },
    empty: { ru: "Загрузок пока нет", en: "No downloads yet", uk: "Завантажень поки немає", be: "Загрузак пакуль няма", zh: "暂无下载", pt: "Nenhum download ainda", bg: "Все още няма изтегляния", he: "אין הורדות עדיין", cs: "Zatím žádná stahování", ro: "Încă nu există descărcări", fr: "Aucun téléchargement pour l'instant", pl: "Brak pobrań", es: "Aún no hay descargas" },
    not_found: { ru: "Файл не найден на DLNA-сервере", en: "File not found on the DLNA server", uk: "Файл не знайдено на DLNA-сервері", be: "Файл не знойдзены на DLNA-серверы", zh: "在 DLNA 服务器上未找到文件", pt: "Arquivo não encontrado no servidor DLNA", bg: "Файлът не е намерен на DLNA сървъра", he: "הקובץ לא נמצא בשרת ה-DLNA", cs: "Soubor nebyl na serveru DLNA nalezen", ro: "Fișierul nu a fost găsit pe serverul DLNA", fr: "Fichier introuvable sur le serveur DLNA", pl: "Nie znaleziono pliku na serwerze DLNA", es: "Archivo no encontrado en el servidor DLNA" },
    retry: { ru: "Повторить", en: "Retry", uk: "Повторити", be: "Паўтарыць", zh: "重试", pt: "Tentar novamente", bg: "Опитай отново", he: "נסו שוב", cs: "Zkusit znovu", ro: "Reîncearcă", fr: "Réessayer", pl: "Ponów", es: "Reintentar" },
    cancel: { ru: "Отменить", en: "Cancel", uk: "Скасувати", be: "Адмяніць", zh: "取消", pt: "Cancelar", bg: "Отказ", he: "ביטול", cs: "Zrušit", ro: "Anulează", fr: "Annuler", pl: "Anuluj", es: "Cancelar" },
    remove: { ru: "Удалить из списка", en: "Remove from list", uk: "Видалити зі списку", be: "Выдаліць са спісу", zh: "从列表中移除", pt: "Remover da lista", bg: "Премахни от списъка", he: "הסרה מהרשימה", cs: "Odebrat ze seznamu", ro: "Elimină din listă", fr: "Retirer de la liste", pl: "Usuń z listy", es: "Quitar de la lista" },
    open_card: { ru: "Открыть карточку", en: "Open card", uk: "Відкрити картку", be: "Адкрыць картку", zh: "打开详情页", pt: "Abrir ficha", bg: "Отвори картата", he: "פתיחת הכרטיס", cs: "Otevřít kartu", ro: "Deschide fișa", fr: "Ouvrir la fiche", pl: "Otwórz kartę", es: "Abrir ficha" },
    remove_files: { ru: "Удалить вместе с файлом", en: "Delete with file", uk: "Видалити разом із файлом", be: "Выдаліць разам з файлам", zh: "连同文件一起删除", pt: "Excluir com o arquivo", bg: "Изтрий заедно с файла", he: "מחיקה יחד עם הקובץ", cs: "Smazat i se souborem", ro: "Șterge împreună cu fișierul", fr: "Supprimer avec le fichier", pl: "Usuń razem z plikiem", es: "Eliminar con el archivo" },
    remove_files_confirm: { ru: "Удалить файл с диска?", en: "Delete the file from disk?", uk: "Видалити файл із диска?", be: "Выдаліць файл з дыска?", zh: "从磁盘删除文件？", pt: "Excluir o arquivo do disco?", bg: "Да се изтрие ли файлът от диска?", he: "למחוק את הקובץ מהדיסק?", cs: "Smazat soubor z disku?", ro: "Ștergi fișierul de pe disc?", fr: "Supprimer le fichier du disque ?", pl: "Usunąć plik z dysku?", es: "¿Eliminar el archivo del disco?" },
    remove_files_yes: { ru: "Удалить файл", en: "Delete file", uk: "Видалити файл", be: "Выдаліць файл", zh: "删除文件", pt: "Excluir arquivo", bg: "Изтрий файла", he: "מחיקת הקובץ", cs: "Smazat soubor", ro: "Șterge fișierul", fr: "Supprimer le fichier", pl: "Usuń plik", es: "Eliminar archivo" },
    remove_files_no: { ru: "Отмена", en: "Cancel", uk: "Скасувати", be: "Скасаваць", zh: "取消", pt: "Cancelar", bg: "Отказ", he: "ביטול", cs: "Zrušit", ro: "Anulează", fr: "Annuler", pl: "Anuluj", es: "Cancelar" },
    status_queued: { ru: "В очереди", en: "Queued", uk: "У черзі", be: "У чарзе", zh: "排队中", pt: "Na fila", bg: "На опашка", he: "בתור", cs: "Ve frontě", ro: "În coadă", fr: "En attente", pl: "W kolejce", es: "En cola" },
    status_downloading: { ru: "Загружается", en: "Downloading", uk: "Завантажується", be: "Спампоўваецца", zh: "下载中", pt: "Baixando", bg: "Изтегля се", he: "בהורדה", cs: "Stahuje se", ro: "Se descarcă", fr: "Téléchargement", pl: "Pobieranie", es: "Descargando" },
    status_processing: { ru: "Обработка", en: "Processing", uk: "Обробка", be: "Апрацоўка", zh: "处理中", pt: "Processando", bg: "Обработка", he: "בעיבוד", cs: "Zpracování", ro: "Procesare", fr: "Traitement", pl: "Przetwarzanie", es: "Procesando" },
    status_done: { ru: "Готово", en: "Done", uk: "Готово", be: "Гатова", zh: "完成", pt: "Concluído", bg: "Готово", he: "הושלם", cs: "Hotovo", ro: "Gata", fr: "Terminé", pl: "Gotowe", es: "Listo" },
    status_failed: { ru: "Ошибка", en: "Error", uk: "Помилка", be: "Памылка", zh: "错误", pt: "Erro", bg: "Грешка", he: "שגיאה", cs: "Chyba", ro: "Eroare", fr: "Erreur", pl: "Błąd", es: "Error" },
    status_canceled: { ru: "Отменено", en: "Canceled", uk: "Скасовано", be: "Адменена", zh: "已取消", pt: "Cancelado", bg: "Отказано", he: "בוטל", cs: "Zrušeno", ro: "Anulat", fr: "Annulé", pl: "Anulowano", es: "Cancelado" },
    status_deleting: { ru: "Удаляется", en: "Deleting", uk: "Видаляється", be: "Выдаляецца", zh: "删除中", pt: "Excluindo", bg: "Изтрива се", he: "נמחק", cs: "Odstraňuje se", ro: "Se șterge", fr: "Suppression", pl: "Usuwanie", es: "Eliminando" },
    card_done: { ru: "готово", en: "ready", uk: "готово", be: "гатова", zh: "已就绪", pt: "pronto", bg: "готово", he: "מוכן", cs: "hotovo", ro: "gata", fr: "prêt", pl: "gotowe", es: "listo" },
    still_downloading: { ru: "Ещё качается: {percent}%", en: "Still downloading: {percent}%", uk: "Ще завантажується: {percent}%", be: "Яшчэ спампоўваецца: {percent}%", zh: "仍在下载：{percent}%", pt: "Ainda baixando: {percent}%", bg: "Още се изтегля: {percent}%", he: "עדיין בהורדה: {percent}%", cs: "Ještě se stahuje: {percent}%", ro: "Încă se descarcă: {percent}%", fr: "Encore en téléchargement : {percent}%", pl: "Wciąż pobierane: {percent}%", es: "Aún descargando: {percent}%" },
    size_mb: { ru: "{value} МБ", en: "{value} MB", uk: "{value} МБ", be: "{value} МБ", zh: "{value} MB", pt: "{value} MB", bg: "{value} МБ", he: "{value} MB", cs: "{value} MB", ro: "{value} MB", fr: "{value} Mo", pl: "{value} MB", es: "{value} MB" },
    size_gb: { ru: "{value} ГБ", en: "{value} GB", uk: "{value} ГБ", be: "{value} ГБ", zh: "{value} GB", pt: "{value} GB", bg: "{value} ГБ", he: "{value} GB", cs: "{value} GB", ro: "{value} GB", fr: "{value} Go", pl: "{value} GB", es: "{value} GB" },
    speed: { ru: "{value} МБ/с", en: "{value} MB/s", uk: "{value} МБ/с", be: "{value} МБ/с", zh: "{value} MB/s", pt: "{value} MB/s", bg: "{value} МБ/с", he: "{value} MB/s", cs: "{value} MB/s", ro: "{value} MB/s", fr: "{value} Mo/s", pl: "{value} MB/s", es: "{value} MB/s" },
    eta: { ru: "осталось {time}", en: "{time} left", uk: "залишилось {time}", be: "засталося {time}", zh: "剩余 {time}", pt: "faltam {time}", bg: "остават {time}", he: "נותרו {time}", cs: "zbývá {time}", ro: "mai rămân {time}", fr: "{time} restant", pl: "pozostało {time}", es: "quedan {time}" },
    settings_title: { ru: "DLNA загрузки", en: "DLNA downloads", uk: "DLNA завантаження", be: "DLNA загрузкі", zh: "DLNA 下载", pt: "Downloads DLNA", bg: "DLNA изтегляния", he: "הורדות DLNA", cs: "Stahování DLNA", ro: "Descărcări DLNA", fr: "Téléchargements DLNA", pl: "Pobieranie DLNA", es: "Descargas DLNA" },
    settings_menu: { ru: "Пункт «Скачать в DLNA» в меню", en: "\"Download to DLNA\" menu item", uk: "Пункт «Завантажити в DLNA» у меню", be: "Пункт «Спампаваць у DLNA» у меню", zh: "菜单中的“下载到 DLNA”", pt: "Item \"Baixar para DLNA\" no menu", bg: "Опция „Изтегли в DLNA“ в менюто", he: "פריט \"הורדה ל-DLNA\" בתפריט", cs: "Položka „Stáhnout do DLNA“ v nabídce", ro: "Elementul „Descarcă în DLNA” în meniu", fr: "Élément « Télécharger vers DLNA » dans le menu", pl: "Pozycja „Pobierz do DLNA” w menu", es: "Opción «Descargar a DLNA» en el menú" },
    settings_server: { ru: "Адрес сервера", en: "Server address", uk: "Адреса сервера", be: "Адрас сервера", zh: "服务器地址", pt: "Endereço do servidor", bg: "Адрес на сървъра", he: "כתובת השרת", cs: "Adresa serveru", ro: "Adresa serverului", fr: "Adresse du serveur", pl: "Adres serwera", es: "Dirección del servidor" },
    err_internal_service: { ru: "Внутренняя ошибка сервиса", en: "Internal service error", uk: "Внутрішня помилка сервісу", be: "Унутраная памылка сэрвісу", zh: "服务内部错误", pt: "Erro interno do serviço", bg: "Вътрешна грешка на услугата", he: "שגיאה פנימית בשירות", cs: "Vnitřní chyba služby", ro: "Eroare internă a serviciului", fr: "Erreur interne du service", pl: "Wewnętrzny błąd usługi", es: "Error interno del servicio" },
    err_no_url: { ru: "Не указана ссылка на видео", en: "No video link given", uk: "Не вказано посилання на відео", be: "Не пазначана спасылка на відэа", zh: "未提供视频链接", pt: "Link do vídeo não informado", bg: "Не е посочена връзка към видеото", he: "לא צוין קישור לווידאו", cs: "Chybí odkaz na video", ro: "Linkul video lipsește", fr: "Lien vidéo manquant", pl: "Nie podano linku do wideo", es: "Falta el enlace del vídeo" },
    err_no_title: { ru: "Не указано название", en: "No title given", uk: "Не вказано назву", be: "Не пазначана назва", zh: "未提供标题", pt: "Título não informado", bg: "Не е посочено заглавие", he: "לא צוין שם", cs: "Chybí název", ro: "Titlul lipsește", fr: "Titre manquant", pl: "Nie podano tytułu", es: "Falta el título" },
    err_bad_field: { ru: "Некорректное поле: {loc}", en: "Invalid field: {loc}", uk: "Некоректне поле: {loc}", be: "Некарэктнае поле: {loc}", zh: "字段无效：{loc}", pt: "Campo inválido: {loc}", bg: "Невалидно поле: {loc}", he: "שדה לא תקין: {loc}", cs: "Neplatné pole: {loc}", ro: "Câmp invalid: {loc}", fr: "Champ invalide : {loc}", pl: "Nieprawidłowe pole: {loc}", es: "Campo no válido: {loc}" },
    err_bad_request: { ru: "Некорректный запрос", en: "Invalid request", uk: "Некоректний запит", be: "Некарэктны запыт", zh: "请求无效", pt: "Solicitação inválida", bg: "Невалидна заявка", he: "בקשה לא תקינה", cs: "Neplatný požadavek", ro: "Cerere invalidă", fr: "Requête invalide", pl: "Nieprawidłowe żądanie", es: "Solicitud no válida" },
    err_not_found: { ru: "Задача не найдена", en: "Task not found", uk: "Завдання не знайдено", be: "Задача не знойдзена", zh: "未找到任务", pt: "Tarefa não encontrada", bg: "Задачата не е намерена", he: "המשימה לא נמצאה", cs: "Úloha nenalezena", ro: "Sarcina nu a fost găsită", fr: "Tâche introuvable", pl: "Nie znaleziono zadania", es: "Tarea no encontrada" },
    err_already_done: { ru: "Уже скачано: {rel}", en: "Already downloaded: {rel}", uk: "Вже завантажено: {rel}", be: "Ужо спампавана: {rel}", zh: "已下载：{rel}", pt: "Já baixado: {rel}", bg: "Вече е изтеглено: {rel}", he: "כבר הורד: {rel}", cs: "Už staženo: {rel}", ro: "Deja descărcat: {rel}", fr: "Déjà téléchargé : {rel}", pl: "Już pobrano: {rel}", es: "Ya descargado: {rel}" },
    err_retry_not_allowed: { ru: "Повторить можно только задачу с ошибкой или отменённую", en: "Only a failed or canceled task can be retried", uk: "Повторити можна лише завдання з помилкою або скасоване", be: "Паўтарыць можна толькі задачу з памылкай або адмененую", zh: "只能重试失败或已取消的任务", pt: "Só é possível repetir uma tarefa com erro ou cancelada", bg: "Може да се повтори само неуспешна или отказана задача", he: "ניתן לנסות שוב רק משימה שנכשלה או בוטלה", cs: "Znovu lze spustit jen neúspěšnou nebo zrušenou úlohu", ro: "Se poate relua doar o sarcină eșuată sau anulată", fr: "Seule une tâche en erreur ou annulée peut être relancée", pl: "Ponowić można tylko zadanie z błędem lub anulowane", es: "Solo se puede reintentar una tarea con error o cancelada" },
    err_bad_token: { ru: "Неверный токен API", en: "Wrong API token", uk: "Невірний токен API", be: "Няправільны токен API", zh: "API 令牌错误", pt: "Token de API inválido", bg: "Грешен API токен", he: "אסימון API שגוי", cs: "Neplatný token API", ro: "Token API greșit", fr: "Jeton API incorrect", pl: "Nieprawidłowy token API", es: "Token de API incorrecto" },
    err_too_large: { ru: "Слишком большой запрос", en: "Request too large", uk: "Завеликий запит", be: "Занадта вялікі запыт", zh: "请求过大", pt: "Solicitação grande demais", bg: "Заявката е твърде голяма", he: "הבקשה גדולה מדי", cs: "Požadavek je příliš velký", ro: "Cerere prea mare", fr: "Requête trop volumineuse", pl: "Żądanie jest zbyt duże", es: "Solicitud demasiado grande" },
    err_still_stopping: { ru: "Задача ещё останавливается, повторите через несколько секунд", en: "The task is still stopping, try again in a few seconds", uk: "Завдання ще зупиняється, повторіть за кілька секунд", be: "Задача яшчэ спыняецца, паўтарыце праз некалькі секунд", zh: "任务仍在停止中，请几秒后重试", pt: "A tarefa ainda está sendo interrompida, tente novamente em alguns segundos", bg: "Задачата още се спира, опитайте отново след няколко секунди", he: "המשימה עדיין נעצרת, נסו שוב בעוד כמה שניות", cs: "Úloha se ještě zastavuje, zkuste to za pár sekund", ro: "Sarcina încă se oprește, reîncercați în câteva secunde", fr: "La tâche est encore en cours d'arrêt, réessayez dans quelques secondes", pl: "Zadanie wciąż się zatrzymuje, spróbuj ponownie za kilka sekund", es: "La tarea aún se está deteniendo, inténtalo de nuevo en unos segundos" },
    err_host_not_found: { ru: "Не удалось найти сервер по ссылке", en: "Could not find the server of the link", uk: "Не вдалося знайти сервер за посиланням", be: "Не ўдалося знайсці сервер па спасылцы", zh: "无法找到链接所指的服务器", pt: "Não foi possível encontrar o servidor do link", bg: "Сървърът от връзката не е намерен", he: "לא ניתן למצוא את השרת של הקישור", cs: "Server z odkazu nebyl nalezen", ro: "Serverul din link nu a fost găsit", fr: "Serveur du lien introuvable", pl: "Nie znaleziono serwera z linku", es: "No se encontró el servidor del enlace" },
    err_bad_link: { ru: "Некорректная ссылка", en: "Invalid link", uk: "Некоректне посилання", be: "Некарэктная спасылка", zh: "链接无效", pt: "Link inválido", bg: "Невалидна връзка", he: "קישור לא תקין", cs: "Neplatný odkaz", ro: "Link invalid", fr: "Lien invalide", pl: "Nieprawidłowy link", es: "Enlace no válido" },
    err_only_http: { ru: "Поддерживаются только ссылки http и https", en: "Only http and https links are supported", uk: "Підтримуються лише посилання http і https", be: "Падтрымліваюцца толькі спасылкі http і https", zh: "仅支持 http 和 https 链接", pt: "Apenas links http e https são suportados", bg: "Поддържат се само http и https връзки", he: "נתמכים רק קישורי http ו-https", cs: "Podporovány jsou jen odkazy http a https", ro: "Sunt acceptate doar linkuri http și https", fr: "Seuls les liens http et https sont pris en charge", pl: "Obsługiwane są tylko linki http i https", es: "Solo se admiten enlaces http y https" },
    err_local_network: { ru: "Ссылка ведёт в локальную сеть, такие не скачиваются", en: "The link points to the local network, such links are not downloaded", uk: "Посилання веде в локальну мережу, такі не завантажуються", be: "Спасылка вядзе ў лакальную сетку, такія не спампоўваюцца", zh: "链接指向本地网络，此类链接不会被下载", pt: "O link aponta para a rede local, esses links não são baixados", bg: "Връзката води към локалната мрежа, такива не се изтеглят", he: "הקישור מוביל לרשת המקומית, קישורים כאלה לא מורדים", cs: "Odkaz vede do místní sítě, takové se nestahují", ro: "Linkul duce în rețeaua locală, astfel de linkuri nu se descarcă", fr: "Le lien mène au réseau local, ces liens ne sont pas téléchargés", pl: "Link prowadzi do sieci lokalnej, takich się nie pobiera", es: "El enlace apunta a la red local, estos enlaces no se descargan" },
    err_too_many_redirects: { ru: "Слишком много перенаправлений", en: "Too many redirects", uk: "Забагато перенаправлень", be: "Занадта шмат перанакіраванняў", zh: "重定向次数过多", pt: "Redirecionamentos demais", bg: "Твърде много пренасочвания", he: "יותר מדי הפניות", cs: "Příliš mnoho přesměrování", ro: "Prea multe redirecționări", fr: "Trop de redirections", pl: "Zbyt wiele przekierowań", es: "Demasiadas redirecciones" },
    err_no_video: { ru: "Файл повреждён: нет видеодорожки", en: "Damaged file: no video track", uk: "Файл пошкоджено: немає відеодоріжки", be: "Файл пашкоджаны: няма відэадарожкі", zh: "文件已损坏：没有视频轨道", pt: "Arquivo danificado: sem faixa de vídeo", bg: "Повреден файл: няма видеозапис", he: "הקובץ פגום: אין רצועת וידאו", cs: "Poškozený soubor: chybí video stopa", ro: "Fișier deteriorat: nu există pistă video", fr: "Fichier endommagé : aucune piste vidéo", pl: "Uszkodzony plik: brak ścieżki wideo", es: "Archivo dañado: sin pista de vídeo" },
    err_zero_duration: { ru: "Файл повреждён: нулевая длительность", en: "Damaged file: zero duration", uk: "Файл пошкоджено: нульова тривалість", be: "Файл пашкоджаны: нулявая працягласць", zh: "文件已损坏：时长为零", pt: "Arquivo danificado: duração zero", bg: "Повреден файл: нулева продължителност", he: "הקובץ פגום: משך אפס", cs: "Poškozený soubor: nulová délka", ro: "Fișier deteriorat: durată zero", fr: "Fichier endommagé : durée nulle", pl: "Uszkodzony plik: zerowa długość", es: "Archivo dañado: duración cero" },
    err_unreadable: { ru: "Файл повреждён: не удалось прочитать", en: "Damaged file: could not be read", uk: "Файл пошкоджено: не вдалося прочитати", be: "Файл пашкоджаны: не ўдалося прачытаць", zh: "文件已损坏：无法读取", pt: "Arquivo danificado: não foi possível ler", bg: "Повреден файл: не може да се прочете", he: "הקובץ פגום: לא ניתן לקרוא", cs: "Poškozený soubor: nelze přečíst", ro: "Fișier deteriorat: nu a putut fi citit", fr: "Fichier endommagé : lecture impossible", pl: "Uszkodzony plik: nie można odczytać", es: "Archivo dañado: no se pudo leer" },
    err_remux_failed: { ru: "Не удалось перепаковать файл", en: "Could not repackage the file", uk: "Не вдалося перепакувати файл", be: "Не ўдалося перапакаваць файл", zh: "无法重新封装文件", pt: "Não foi possível reempacotar o arquivo", bg: "Файлът не можа да се препакетира", he: "לא ניתן לארוז מחדש את הקובץ", cs: "Soubor se nepodařilo přebalit", ro: "Fișierul nu a putut fi reîmpachetat", fr: "Impossible de réempaqueter le fichier", pl: "Nie udało się przepakować pliku", es: "No se pudo reempaquetar el archivo" },
    err_file_exists: { ru: "Файл уже существует: {rel}", en: "File already exists: {rel}", uk: "Файл уже існує: {rel}", be: "Файл ужо існуе: {rel}", zh: "文件已存在：{rel}", pt: "O arquivo já existe: {rel}", bg: "Файлът вече съществува: {rel}", he: "הקובץ כבר קיים: {rel}", cs: "Soubor už existuje: {rel}", ro: "Fișierul există deja: {rel}", fr: "Le fichier existe déjà : {rel}", pl: "Plik już istnieje: {rel}", es: "El archivo ya existe: {rel}" },
    err_internal_download: { ru: "Внутренняя ошибка загрузки", en: "Internal download error", uk: "Внутрішня помилка завантаження", be: "Унутраная памылка спампоўкі", zh: "下载内部错误", pt: "Erro interno do download", bg: "Вътрешна грешка при изтеглянето", he: "שגיאה פנימית בהורדה", cs: "Vnitřní chyba stahování", ro: "Eroare internă de descărcare", fr: "Erreur interne du téléchargement", pl: "Wewnętrzny błąd pobierania", es: "Error interno de descarga" },
    err_no_output: { ru: "Загрузка завершилась, но файл не найден", en: "The download finished but the file was not found", uk: "Завантаження завершилося, але файл не знайдено", be: "Спампоўка завершылася, але файл не знойдзены", zh: "下载已完成，但未找到文件", pt: "O download terminou, mas o arquivo não foi encontrado", bg: "Изтеглянето приключи, но файлът не е намерен", he: "ההורדה הסתיימה אך הקובץ לא נמצא", cs: "Stahování skončilo, ale soubor nebyl nalezen", ro: "Descărcarea s-a încheiat, dar fișierul nu a fost găsit", fr: "Le téléchargement est terminé mais le fichier est introuvable", pl: "Pobieranie zakończone, ale nie znaleziono pliku", es: "La descarga terminó, pero no se encontró el archivo" },
    err_expired: { ru: "Ссылка устарела, отправьте заново из Lampa", en: "The link has expired, send it again from Lampa", uk: "Посилання застаріло, надішліть заново з Lampa", be: "Спасылка састарэла, адпраўце нанова з Lampa", zh: "链接已过期，请从 Lampa 重新发送", pt: "O link expirou, envie novamente pelo Lampa", bg: "Връзката е изтекла, изпратете я отново от Lampa", he: "הקישור פג תוקף, שלחו שוב מ-Lampa", cs: "Odkaz vypršel, pošlete ho znovu z Lampa", ro: "Linkul a expirat, trimiteți-l din nou din Lampa", fr: "Le lien a expiré, renvoyez-le depuis Lampa", pl: "Link wygasł, wyślij go ponownie z Lampa", es: "El enlace caducó, envíalo de nuevo desde Lampa" },
    err_failed_attempts: { ru: "Загрузка не удалась после 3 попыток: {reason}", en: "Download failed after 3 attempts: {reason}", uk: "Завантаження не вдалося після 3 спроб: {reason}", be: "Спампоўка не ўдалася пасля 3 спроб: {reason}", zh: "尝试 3 次后下载失败：{reason}", pt: "O download falhou após 3 tentativas: {reason}", bg: "Изтеглянето се провали след 3 опита: {reason}", he: "ההורדה נכשלה אחרי 3 ניסיונות: {reason}", cs: "Stahování selhalo po 3 pokusech: {reason}", ro: "Descărcarea a eșuat după 3 încercări: {reason}", fr: "Échec du téléchargement après 3 tentatives : {reason}", pl: "Pobieranie nie powiodło się po 3 próbach: {reason}", es: "La descarga falló tras 3 intentos: {reason}" },
    err_no_space: { ru: "Недостаточно места на диске: свободно {free} ГБ, нужно {need} ГБ", en: "Not enough disk space: {free} GB free, {need} GB needed", uk: "Недостатньо місця на диску: вільно {free} ГБ, потрібно {need} ГБ", be: "Не хапае месца на дыску: вольна {free} ГБ, патрэбна {need} ГБ", zh: "磁盘空间不足：可用 {free} GB，需要 {need} GB", pt: "Espaço em disco insuficiente: {free} GB livres, {need} GB necessários", bg: "Недостатъчно място на диска: свободни {free} ГБ, нужни {need} ГБ", he: "אין מספיק מקום בדיסק: פנויים {free} GB, נדרשים {need} GB", cs: "Nedostatek místa na disku: volno {free} GB, potřeba {need} GB", ro: "Spațiu insuficient pe disc: liber {free} GB, necesar {need} GB", fr: "Espace disque insuffisant : {free} Go libres, {need} Go nécessaires", pl: "Za mało miejsca na dysku: wolne {free} GB, potrzeba {need} GB", es: "Espacio en disco insuficiente: {free} GB libres, se necesitan {need} GB" },
    err_temp_gone: { ru: "Временная папка загрузки удалена во время скачивания", en: "The download's temporary folder was deleted during the download", uk: "Тимчасову теку завантаження видалено під час завантаження", be: "Часовая папка спампоўкі выдалена падчас спампоўкі", zh: "下载过程中临时文件夹被删除", pt: "A pasta temporária do download foi excluída durante o download", bg: "Временната папка на изтеглянето е изтрита по време на изтеглянето", he: "התיקייה הזמנית של ההורדה נמחקה במהלך ההורדה", cs: "Dočasná složka stahování byla během stahování smazána", ro: "Dosarul temporar al descărcării a fost șters în timpul descărcării", fr: "Le dossier temporaire a été supprimé pendant le téléchargement", pl: "Folder tymczasowy został usunięty podczas pobierania", es: "La carpeta temporal de la descarga se eliminó durante la descarga" },
    err_stalled: { ru: "Загрузка зависла: нет новых данных {minutes} мин", en: "Download stalled: no new data for {minutes} min", uk: "Завантаження зависло: немає нових даних {minutes} хв", be: "Спампоўка завісла: няма новых даных {minutes} хв", zh: "下载卡住：{minutes} 分钟没有新数据", pt: "Download travado: sem novos dados há {minutes} min", bg: "Изтеглянето заби: няма нови данни {minutes} мин", he: "ההורדה נתקעה: אין נתונים חדשים {minutes} דק'", cs: "Stahování se zaseklo: žádná nová data {minutes} min", ro: "Descărcarea s-a blocat: fără date noi de {minutes} min", fr: "Téléchargement bloqué : aucune nouvelle donnée depuis {minutes} min", pl: "Pobieranie utknęło: brak nowych danych od {minutes} min", es: "Descarga atascada: sin datos nuevos durante {minutes} min" },
    err_exit_code: { ru: "Загрузка завершилась с ошибкой (код {code})", en: "Download ended with an error (code {code})", uk: "Завантаження завершилося з помилкою (код {code})", be: "Спампоўка завершылася з памылкай (код {code})", zh: "下载出错结束（代码 {code}）", pt: "O download terminou com erro (código {code})", bg: "Изтеглянето завърши с грешка (код {code})", he: "ההורדה הסתיימה בשגיאה (קוד {code})", cs: "Stahování skončilo chybou (kód {code})", ro: "Descărcarea s-a încheiat cu eroare (cod {code})", fr: "Le téléchargement s'est terminé par une erreur (code {code})", pl: "Pobieranie zakończyło się błędem (kod {code})", es: "La descarga terminó con un error (código {code})" }
  };

  var SCREEN_COMPONENT = 'lnd_downloads';
  var REFRESH_MS = 10000;
  var ACTIVE_STATUSES = { queued: true, downloading: true, processing: true };

  var CARD_BUTTON_CLASS = 'lnd-card-button';

  var ICON_DOWNLOAD = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">' +
    '<path fill="currentColor" d="M11 3h2v9.17l3.59-3.58L18 10l-6 6-6-6 1.41-1.41L11 12.17V3zM4 18h16v2H4z"/><\/svg>';

  function noop() {}

  function fill(text, params) {
    if (!params) return text;
    return text.replace(/\{(\w+)\}/g, function (whole, name) {
      var value = Object.prototype.hasOwnProperty.call(params, name) ? params[name] : null;
      return value === null || value === undefined ? whole : String(value);
    });
  }

  // The text for `key` in Lampa's current language, with {name} placeholders filled from `params`.
  function t(key, params) {
    var text = null;
    try {
      if (Lampa.Lang && typeof Lampa.Lang.translate === 'function') {
        var translated = Lampa.Lang.translate('lnd_' + key);
        if (typeof translated === 'string' && translated && translated !== 'lnd_' + key) text = translated;
      }
    } catch (e) {}
    if (text === null) text = L10N[key] ? L10N[key].ru : key;
    return fill(text, params);
  }

  // A message from the service in Lampa's language when its code is known, its own text otherwise.
  function serviceText(code, params, fallback) {
    if (typeof code === 'string' && L10N['err_' + code]) return t('err_' + code, isObject(params) ? params : null);
    return fallback;
  }

  function addTranslations() {
    if (!Lampa.Lang || typeof Lampa.Lang.add !== 'function') return;
    var data = {};
    for (var key in L10N) {
      if (Object.prototype.hasOwnProperty.call(L10N, key)) data['lnd_' + key] = L10N[key];
    }
    Lampa.Lang.add(data);
  }

  function trimSlash(value) {
    return String(value || '').replace(/\/+$/, '');
  }

  function isObject(value) {
    return !!value && typeof value === 'object' && Object.prototype.toString.call(value) !== '[object Array]';
  }

  function storageGet(name, fallback) {
    try {
      if (Lampa.Storage && typeof Lampa.Storage.get === 'function') {
        var value = Lampa.Storage.get(name, fallback);
        if (value !== null && value !== undefined && value !== '') return value;
      }
    } catch (e) {}
    return fallback;
  }

  function menuEnabled() {
    var value = storageGet('lnd_menu_enabled', true);
    return !(value === false || value === 'false');
  }

  // The stored address may be typed without a scheme ("192.168.1.5:8787"); plain HTTP is assumed then.
  function serverBase() {
    var base = String(storageGet('lnd_server', SERVER) || SERVER).replace(/^\s+|\s+$/g, '');
    if (base && !/^[a-z][a-z0-9+.\-]*:\/\//i.test(base)) base = 'http://' + base;
    return trimSlash(base);
  }

  function notify(text) {
    try {
      if (Lampa.Noty && typeof Lampa.Noty.show === 'function') Lampa.Noty.show(text);
    } catch (e) {}
  }

  // Sends a JSON request to the download service. onOk gets 2xx answers; onFail gets everything
  // else, with status 0 for network errors and timeouts. Exactly one of them is called.
  function request(method, path, body, onOk, onFail) {
    var finished = false;

    function finish(callback, status, json) {
      if (finished) return;
      finished = true;
      callback(status, json);
    }

    try {
      var xhr = new XMLHttpRequest();
      xhr.open(method, serverBase() + path, true);
      xhr.timeout = REQUEST_TIMEOUT_MS;
      xhr.setRequestHeader('Content-Type', 'application/json');
      if (TOKEN) xhr.setRequestHeader('X-Api-Token', TOKEN);
      xhr.onload = function () {
        var json = null;
        try {
          json = JSON.parse(xhr.responseText);
        } catch (e) {}
        if (xhr.status >= 200 && xhr.status < 300) finish(onOk, xhr.status, json);
        else finish(onFail, xhr.status, json);
      };
      xhr.onerror = function () {
        finish(onFail, 0, null);
      };
      xhr.ontimeout = function () {
        finish(onFail, 0, null);
      };
      xhr.send(body === undefined || body === null ? null : JSON.stringify(body));
    } catch (e) {
      finish(onFail, 0, null);
    }
  }

  function hostOf(url) {
    var match = /^[a-z][a-z0-9+.\-]*:\/\/(?:[^@\/?#]*@)?(\[[^\]]*\]|[^:\/?#]*)/i.exec(String(url || ''));
    return match ? match[1].toLowerCase() : '';
  }

  function isPrivateIPv4(host) {
    var match = /^(\d{1,3})\.(\d{1,3})\.\d{1,3}\.\d{1,3}$/.exec(host);
    if (!match) return false;
    var a = parseInt(match[1], 10);
    var b = parseInt(match[2], 10);
    return a === 127 || a === 10 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31) ||
      (a === 169 && b === 254);
  }

  // Addresses on the home network: the player plays them directly, there is nothing to cache.
  function isLocalUrl(url) {
    var host = hostOf(url);
    if (!host) return false;
    if (host === 'localhost' || host === '[::1]') return true;
    if (/\.local$/.test(host)) return true;
    if (isPrivateIPv4(host)) return true;
    return host === hostOf(SERVER) || host === hostOf(serverBase()) || host === hostOf(LAMPAC);
  }

  function shouldOffer(data) {
    return menuEnabled() && !!data && typeof data.url === 'string' && /^https?:\/\//i.test(data.url) &&
      !isLocalUrl(data.url) && !data.iptv && !data.torrent_hash;
  }

  // The movie or show card behind this launch: online sources open their own screen with the
  // card in "movie", the card screen keeps it in "card".
  function findCard(data) {
    if (isObject(data.card)) return data.card;
    try {
      var active = Lampa.Activity && typeof Lampa.Activity.active === 'function' ? Lampa.Activity.active() : null;
      if (active) {
        if (isObject(active.movie)) return active.movie;
        if (isObject(active.card)) return active.card;
      }
    } catch (e) {}
    return null;
  }

  function toInt(value) {
    var number = parseInt(value, 10);
    return isNaN(number) ? null : number;
  }

  function nonEmptyString(value) {
    return typeof value === 'string' && value ? value : null;
  }

  function firstUrl(value) {
    return String(value).split(' or ')[0];
  }

  // Only string values; the service splits "a or b" pairs itself.
  function stringEntries(source) {
    if (!isObject(source)) return null;
    var result = {};
    var any = false;
    for (var key in source) {
      if (Object.prototype.hasOwnProperty.call(source, key) && typeof source[key] === 'string') {
        result[key] = source[key];
        any = true;
      }
    }
    return any ? result : null;
  }

  function selectedQuality(qualities, url) {
    if (!qualities) return null;
    var current = firstUrl(url);
    for (var key in qualities) {
      if (Object.prototype.hasOwnProperty.call(qualities, key) && firstUrl(qualities[key]) === current) return key;
    }
    return null;
  }

  // A plain JSON copy, so a card with functions or cycles cannot break the request.
  function plainCopy(value) {
    try {
      return JSON.parse(JSON.stringify(value));
    } catch (e) {
      return null;
    }
  }

  function thumbUrl(card) {
    try {
      if (card && card.backdrop_path && Lampa.Api && typeof Lampa.Api.img === 'function') {
        return nonEmptyString(Lampa.Api.img(card.backdrop_path, 'w400'));
      }
    } catch (e) {}
    return null;
  }

  // TMDB show cards have name/original_name, movie cards have title/original_title.
  function isTvCard(card) {
    return !!(card.name || card.original_name || card.number_of_seasons);
  }

  function buildPayload(data, card) {
    var c = card || {};
    var isTv = isTvCard(c);
    var date = String(c.release_date || c.first_air_date || '');
    var year = /^\d{4}/.test(date) ? parseInt(date.substring(0, 4), 10) : null;
    var qualities = stringEntries(data.quality);
    var title = isTv ? (c.name || c.title) : (c.title || c.name);

    return {
      url: data.url,
      title: nonEmptyString(title) || nonEmptyString(data.title) || '',
      qualities: qualities,
      selected_quality: selectedQuality(qualities, data.url),
      url_reserve: nonEmptyString(data.url_reserve),
      media_type: isTv ? 'tv' : 'movie',
      original_title: nonEmptyString(c.original_title || c.original_name),
      year: year,
      tmdb_id: typeof c.id === 'number' || /^\d+$/.test(String(c.id)) ? toInt(c.id) : null,
      season: toInt(data.season),
      episode: toInt(data.episode),
      file_title: nonEmptyString(data.title),
      headers: stringEntries(data.headers),
      voice_name: nonEmptyString(data.voice_name),
      card: card ? plainCopy(card) : null,
      season_data: null,
      thumb_url: thumbUrl(card)
    };
  }

  // Episode list of the season, so the DLNA library shows episode names. Waits a short
  // while at most: the download must not depend on TMDB being reachable.
  function withSeasonData(payload, card, done) {
    var sent = false;
    var timer = null;

    function finish(seasonData) {
      if (sent) return;
      sent = true;
      if (timer !== null) clearTimeout(timer);
      if (isObject(seasonData)) payload.season_data = seasonData;
      done(payload);
    }

    var seasons = null;
    try {
      seasons = Lampa.Api.sources.tmdb.seasons;
    } catch (e) {}

    if (payload.media_type !== 'tv' || payload.season === null || !card || !card.id || typeof seasons !== 'function') {
      finish(null);
      return;
    }

    timer = setTimeout(function () {
      finish(null);
    }, SEASON_WAIT_MS);

    try {
      seasons.call(Lampa.Api.sources.tmdb, card, [payload.season], function (result) {
        finish(isObject(result) ? result[String(payload.season)] : null);
      });
    } catch (e) {
      finish(null);
    }
  }

  function reportAnswer(status, json) {
    var detail = json && typeof json.detail === 'string' ? json.detail : '';
    if (detail && json) detail = serviceText(json.code, json.params, detail);
    if (status === 0) notify(t('unreachable'));
    else if (status === 401) notify(t('bad_token'));
    else if (detail) notify(detail);
    else notify(t('server_error', { status: status }));
  }

  function sendDownload(data) {
    var card = findCard(data);
    var payload = buildPayload(data, card);
    if (!payload.title) {
      notify(t('no_title'));
      return;
    }
    withSeasonData(payload, card, function (body) {
      request('POST', '/api/downloads', body, function (status) {
        notify(t(status === 200 ? 'exists' : 'sent'));
      }, reportAnswer);
    });
  }

  function currentController() {
    try {
      var enabled = Lampa.Controller.enabled();
      if (enabled && enabled.name) return enabled.name;
    } catch (e) {}
    return 'content';
  }

  function restoreController(name) {
    try {
      Lampa.Controller.toggle(name);
    } catch (e) {}
  }

  // Player data for a row of the online source's long-press menu. `extra` is what the
  // source resolved for the row ({file, quality}); `element` is the row itself (title,
  // season, episode, voice). A file of "a or b" carries a reserve address.
  function contextData(extra, element) {
    var row = isObject(element) ? element : {};
    var file = typeof extra.file === 'string' ? extra.file : '';
    var urls = file.split(' or ');
    return {
      url: urls[0],
      url_reserve: urls.length > 1 ? urls[1] : null,
      quality: extra.quality,
      title: row.title,
      season: row.season,
      episode: row.episode,
      voice_name: row.voice_name
    };
  }

  // Lampac online sources (showy and the like) build their long-press menu for a video row
  // and let other plugins add items through window.lampac_online_context_menu: push() adds
  // items, onSelect() runs the chosen one. Another plugin's hook, if any, keeps working.
  function addContextMenuItem() {
    var previous = window.lampac_online_context_menu;
    window.lampac_online_context_menu = {
      push: function (menu, extra, params) {
        try {
          if (previous && typeof previous.push === 'function') previous.push(menu, extra, params);
        } catch (e) {}
        try {
          if (!isObject(extra) || !menu || typeof menu.push !== 'function') return;
          var data = contextData(extra, params && params.element);
          if (shouldOffer(data)) menu.push({ title: t('download'), lnd_download: data });
        } catch (e) {}
      },
      onSelect: function (item, params) {
        try {
          if (previous && typeof previous.onSelect === 'function') previous.onSelect(item, params);
        } catch (e) {}
        if (item && isObject(item.lnd_download)) sendDownload(item.lnd_download);
      }
    };
  }

  // Lampac's DLNA plugin shows the downloaded library inside Lampa; load it unless it is already there.
  function loadDlna() {
    if (window.plugin_lampac_dlna || !LAMPAC) return;
    try {
      Lampa.Utils.putScriptAsync([trimSlash(LAMPAC) + '/dlna.js'], noop);
    } catch (e) {}
  }


  function pad2(value) {
    return value < 10 ? '0' + value : String(value);
  }

  // Remaining time as mm:ss, or h:mm:ss from one hour up.
  function formatEta(seconds) {
    var total = Math.max(0, Math.round(seconds));
    var hours = Math.floor(total / 3600);
    var minutes = Math.floor(total % 3600 / 60);
    var rest = total % 60;
    return hours ? hours + ':' + pad2(minutes) + ':' + pad2(rest) : pad2(minutes) + ':' + pad2(rest);
  }

  function isNumber(value) {
    return typeof value === 'number' && !isNaN(value);
  }

  function statusText(task) {
    var key = 'status_' + task.status;
    var text = L10N[key] ? t(key) : String(task.status || '');
    if (task.status === 'failed' && task.error) text += ': ' + serviceText(task.error_code, task.error_params, task.error);
    return text;
  }

  // One line per download: name · status, and for running ones progress, speed and time left.
  // A byte count for people: whole megabytes below 1 GB, gigabytes with two decimals above.
  function formatSize(bytes) {
    if (bytes >= 1073741824) return t('size_gb', { value: (bytes / 1073741824).toFixed(2) });
    return t('size_mb', { value: String(Math.round(bytes / 1048576)) });
  }

  // "1.25 ГБ / 2.95 ГБ"; "850 МБ / ?" while the total is not known yet.
  function sizeText(task) {
    if (!isNumber(task.downloaded_bytes)) return null;
    if (isNumber(task.total_bytes) && task.total_bytes > 0) {
      return formatSize(task.downloaded_bytes) + ' / ' + formatSize(task.total_bytes);
    }
    return task.downloaded_bytes > 0 ? formatSize(task.downloaded_bytes) + ' / ?' : null;
  }

  function taskLine(task) {
    var parts = [task.display_name || '', statusText(task)];
    if (task.status === 'done' && isNumber(task.downloaded_bytes) && task.downloaded_bytes > 0) {
      parts.push(formatSize(task.downloaded_bytes));
    }
    if (ACTIVE_STATUSES[task.status]) {
      if (isNumber(task.progress)) parts.push(Math.floor(task.progress) + '%');
      var size = sizeText(task);
      if (size) parts.push(size);
      if (isNumber(task.speed_bps)) parts.push(t('speed', { value: (task.speed_bps / 1048576).toFixed(1) }));
      if (isNumber(task.eta_seconds)) parts.push(t('eta', { time: formatEta(task.eta_seconds) }));
    }
    return parts.join(' · ');
  }

  // A task sent from a TMDB card can open that card again.
  function hasCard(task) {
    return isNumber(task.tmdb_id) && (task.media_type === 'movie' || task.media_type === 'tv');
  }

  function taskActions(task) {
    // Being removed: nothing left to do with it.
    if (task.status === 'deleting') return [];
    var card = hasCard(task) ? [{ title: t('open_card'), lnd_action: 'card' }] : [];
    var remove = [{ title: t('remove'), lnd_action: 'delete' }];
    if (ACTIVE_STATUSES[task.status]) return [{ title: t('cancel'), lnd_action: 'delete' }].concat(card);
    if (task.status === 'done') {
      return [{ title: t('watch'), lnd_action: 'watch' }].concat(card, remove,
        [{ title: t('remove_files'), lnd_action: 'remove_files' }]);
    }
    if (task.status === 'failed' || task.status === 'canceled') {
      return [{ title: t('retry'), lnd_action: 'retry' }].concat(card, remove);
    }
    return card.concat(remove);
  }

  // Opens the movie or show page in Lampa, the way its own lists open a TMDB card. The
  // titles are there before the card loads, for the header and for other plugins.
  function openCard(task) {
    var card = { id: task.tmdb_id, source: 'tmdb' };
    var activity = { url: '', component: 'full', id: task.tmdb_id, method: task.media_type, source: 'tmdb' };
    if (typeof task.title === 'string' && task.title) {
      activity.title = task.title;
      card[task.media_type === 'tv' ? 'name' : 'title'] = task.title;
    }
    if (typeof task.original_title === 'string' && task.original_title) {
      card[task.media_type === 'tv' ? 'original_name' : 'original_title'] = task.original_title;
    }
    activity.card = card;
    try {
      Lampa.Activity.push(activity);
    } catch (e) {
      notify(t('not_found'));
    }
  }

  // Plays a finished download: the library gives the address Lampac streams it from.
  function watchTask(task) {
    if (task.tmdb_id === null || task.tmdb_id === undefined || !task.media_type) {
      notify(t('not_found'));
      return;
    }
    var path = '/api/library?tmdb_id=' + encodeURIComponent(task.tmdb_id) +
      '&media_type=' + encodeURIComponent(task.media_type);
    request('GET', path, null, function (status, json) {
      var items = json && typeof json.length === 'number' ? json : [];
      for (var i = 0; i < items.length; i++) {
        if (items[i] && items[i].task_id === task.id && items[i].stream_url) {
          var data = { title: task.display_name || '', url: items[i].stream_url };
          // The same watch position as online viewing and the card button.
          var card = {};
          if (typeof task.original_title === 'string') card.original_title = task.original_title;
          addTimeline(data, card, items[i]);
          Lampa.Player.play(data);
          return;
        }
      }
      notify(t('not_found'));
    }, reportAnswer);
  }

  // Moves the remote focus with Lampa's global Navigator; false when it cannot move that way.
  function navigate(direction) {
    try {
      if (Navigator.canmove(direction)) {
        Navigator.move(direction);
        return true;
      }
    } catch (e) {}
    return false;
  }

  // The downloads screen ("Загрузки"): the list of downloads, refreshed while it is on screen.
  function DownloadsScreen() {
    var self = this;
    var scroll = new Lampa.Scroll({ mask: true, over: true });
    var html = $('<div>');
    var body = $('<div>').addClass('lnd-downloads');
    var message = $('<div>').addClass('lnd-downloads__empty');
    var rows = {};
    var tasks = {};
    var order = [];
    var last = null;
    var timer = null;
    var loading = false;
    // A refresh asked for while one is in flight runs again once that one finishes.
    var reloadAfter = false;
    var destroyed = false;
    var controller = null;

    function ours() {
      try {
        return !!controller && Lampa.Controller.enabled().controller === controller;
      } catch (e) {
        return false;
      }
    }

    // Hands the current rows to the remote control, if this screen has focus now.
    function refocus() {
      if (!ours()) return;
      try {
        Lampa.Controller.collectionSet(scroll.render());
        Lampa.Controller.collectionFocus(last || false, scroll.render());
      } catch (e) {}
    }

    function loaderOff() {
      try {
        if (self.activity) self.activity.loader(false);
      } catch (e) {}
    }

    function showMessage(text) {
      for (var id in rows) {
        if (Object.prototype.hasOwnProperty.call(rows, id)) rows[id].remove();
      }
      rows = {};
      tasks = {};
      order = [];
      last = null;
      body.empty();
      message.text(text);
      body.append(message);
      refocus();
    }

    function openActions(id) {
      var task = tasks[id];
      var actions = task ? taskActions(task) : [];
      if (!actions.length || !Lampa.Select || typeof Lampa.Select.show !== 'function') return;
      Lampa.Select.show({
        title: task.display_name || t('screen_title'),
        items: actions,
        onSelect: function (item) {
          restoreController('content');
          if (item.lnd_action === 'watch') watchTask(task);
          else if (item.lnd_action === 'card') openCard(task);
          else if (item.lnd_action === 'retry') changeTask('POST', '/api/downloads/' + encodeURIComponent(task.id) + '/retry');
          else if (item.lnd_action === 'remove_files') confirmRemoveFiles(task);
          else changeTask('DELETE', '/api/downloads/' + encodeURIComponent(task.id));
        },
        onBack: function () {
          restoreController('content');
        }
      });
    }

    // Deleting the file cannot be undone, so it is asked once more.
    function confirmRemoveFiles(task) {
      Lampa.Select.show({
        title: t('remove_files_confirm'),
        items: [
          { title: t('remove_files_yes'), lnd_action: 'yes' },
          { title: t('remove_files_no'), lnd_action: 'no' }
        ],
        onSelect: function (item) {
          restoreController('content');
          if (item.lnd_action === 'yes') {
            changeTask('DELETE', '/api/downloads/' + encodeURIComponent(task.id) + '?files=true');
          }
        },
        onBack: function () {
          restoreController('content');
        }
      });
    }

    function changeTask(method, path) {
      request(method, path, null, function () {
        load();
      }, function (status, json) {
        // A task already gone, by a second tap or a removal that just finished: nothing to report.
        if (method === 'DELETE' && status === 404) load();
        else reportAnswer(status, json);
      });
    }

    function makeRow(id) {
      var row = $('<div>').addClass('lnd-downloads__item selector');
      row.on('hover:focus', function () {
        last = row;
        try {
          scroll.update(row, true);
        } catch (e) {}
      });
      row.on('hover:enter hover:long', function () {
        last = row;
        openActions(id);
      });
      return row;
    }

    // Updates rows in place so the focused row keeps focus between refreshes.
    function draw(list) {
      if (!list.length) {
        showMessage(t('empty'));
        return;
      }
      var nextRows = {};
      var nextTasks = {};
      var nextOrder = [];
      message.remove();
      for (var i = 0; i < list.length; i++) {
        var task = list[i];
        if (!task || task.id === undefined || task.id === null || nextRows[String(task.id)]) continue;
        var id = String(task.id);
        var row = rows[id] || makeRow(id);
        row.text(taskLine(task));
        nextRows[id] = row;
        nextTasks[id] = task;
        nextOrder.push(id);
      }
      for (var old in rows) {
        if (Object.prototype.hasOwnProperty.call(rows, old) && !nextRows[old]) {
          if (last === rows[old]) last = null;
          rows[old].remove();
        }
      }
      var changed = nextOrder.join('\n') !== order.join('\n');
      if (changed) {
        for (var j = 0; j < nextOrder.length; j++) body.append(nextRows[nextOrder[j]]);
      }
      rows = nextRows;
      tasks = nextTasks;
      order = nextOrder;
      if (changed) refocus();
    }

    function finishLoad() {
      loading = false;
      if (reloadAfter && !destroyed) {
        reloadAfter = false;
        load();
      }
    }

    function load() {
      if (destroyed) return;
      if (loading) {
        reloadAfter = true;
        return;
      }
      loading = true;
      request('GET', '/api/downloads', null, function (status, json) {
        if (!destroyed) {
          loaderOff();
          draw(json && typeof json.length === 'number' ? json : []);
        }
        finishLoad();
      }, function () {
        if (!destroyed) {
          loaderOff();
          showMessage(t('unreachable'));
        }
        finishLoad();
      });
    }

    // A periodic tick is simply skipped while a request is in flight; the next tick catches up.
    function poll() {
      if (!loading) load();
    }

    function startPolling() {
      if (timer === null && !destroyed) timer = setInterval(poll, REFRESH_MS);
    }

    function stopPolling() {
      if (timer !== null) clearInterval(timer);
      timer = null;
    }

    this.create = function () {
      html.append(scroll.render());
      scroll.append(body);
      try {
        if (self.activity) self.activity.loader(true);
      } catch (e) {}
      load();
      return this.render();
    };

    this.start = function () {
      controller = {
        toggle: function () {
          Lampa.Controller.collectionSet(scroll.render());
          Lampa.Controller.collectionFocus(last || false, scroll.render());
        },
        left: function () {
          if (!navigate('left')) Lampa.Controller.toggle('menu');
        },
        right: function () {
          navigate('right');
        },
        up: function () {
          if (!navigate('up')) Lampa.Controller.toggle('head');
        },
        down: function () {
          navigate('down');
        },
        back: function () {
          Lampa.Activity.backward();
        }
      };
      Lampa.Controller.add('content', controller);
      Lampa.Controller.toggle('content');
      startPolling();
      poll();
    };

    this.pause = function () {
      stopPolling();
    };

    this.stop = function () {
      stopPolling();
    };

    this.render = function () {
      return html;
    };

    this.destroy = function () {
      destroyed = true;
      stopPolling();
      try {
        scroll.destroy();
      } catch (e) {}
      html.remove();
      html.empty();
      rows = {};
      tasks = {};
    };
  }

  function openScreen() {
    Lampa.Activity.push({ component: SCREEN_COMPONENT, title: t('screen_title'), url: '' });
  }

  function addMenuItem() {
    if (window.lnd_menu_item_added) return;
    var list = $('.menu .menu__list').eq(0);
    if (!list.length) return;
    var item = $('<li>').addClass('menu__item selector');
    item.append($('<div>').addClass('menu__ico').html(ICON_DOWNLOAD));
    item.append($('<div>').addClass('menu__text').text(t('screen_title')));
    item.on('hover:enter', openScreen);
    list.append(item);
    window.lnd_menu_item_added = true;
  }

  // A header button right after Lampa's search icon; at the start of the header icons when
  // there is no search icon.
  function addHeadButton() {
    if (window.lnd_head_button_added) return;
    var button = $('<div>').addClass('head__action selector lnd-head-button').html(ICON_DOWNLOAD);
    button.on('hover:enter', openScreen);
    var search = $('.head .open--search').eq(0);
    if (search.length) {
      search.after(button);
    } else {
      var actions = $('.head .head__actions').eq(0);
      if (!actions.length) return;
      actions.prepend(button);
    }
    window.lnd_head_button_added = true;
  }

  var SCREEN_CSS = '.lnd-downloads{padding:1.5em}' +
    '.lnd-downloads__item{padding:1em 1.2em;margin-bottom:0.5em;border-radius:0.5em;' +
    'background-color:rgba(255,255,255,0.06);font-size:1.3em;line-height:1.4}' +
    '.lnd-downloads__item.focus{background-color:#fff;color:#000}' +
    '.lnd-downloads__empty{padding:1em 0;font-size:1.4em;opacity:0.7}';

  function addStyles() {
    try {
      var style = document.createElement('style');
      style.textContent = SCREEN_CSS;
      document.head.appendChild(style);
    } catch (e) {}
  }

  function addScreen() {
    if (typeof $ !== 'function' || !Lampa.Component || !Lampa.Scroll || !Lampa.Activity) return;
    addStyles();
    Lampa.Component.add(SCREEN_COMPONENT, DownloadsScreen);

    function onReady() {
      try {
        addMenuItem();
      } catch (e) {}
      try {
        addHeadButton();
      } catch (e) {}
    }

    if (window.appready) onReady();
    else if (Lampa.Listener && typeof Lampa.Listener.follow === 'function') {
      Lampa.Listener.follow('app', function (event) {
        if (event && event.type === 'ready') onReady();
      });
    }
  }

  // ---- The «DLNA» button on the movie or show card: plays files already downloaded.

  function isPlayable(item) {
    return item.status === 'done' && typeof item.stream_url === 'string' && item.stream_url !== '';
  }

  // Whole percent, never shown as 100 while the file is still being made.
  function percentOf(item) {
    var value = isNumber(item.progress) ? Math.floor(item.progress) : 0;
    return Math.max(0, Math.min(99, value));
  }

  function maxPercent(items) {
    var best = 0;
    for (var i = 0; i < items.length; i++) best = Math.max(best, percentOf(items[i]));
    return best;
  }

  function hasEpisode(item) {
    return isNumber(item.season) && isNumber(item.episode);
  }

  function episodeCode(item) {
    return 'S' + pad2(item.season) + 'E' + pad2(item.episode);
  }

  function fileName(item) {
    var path = nonEmptyString(item.relative_path);
    return path ? path.split('/').pop() : '';
  }

  // Watch position key, built exactly like the showy online plugin does, so a film started
  // online continues from the same place here and back. showy always uses the card's
  // original_title, for shows too; a missing one becomes an empty string in join().
  function timelineHash(card, item) {
    if (item.season) {
      return Lampa.Utils.hash([item.season, item.season > 10 ? ':' : '', item.episode, card.original_title].join(''));
    }
    return Lampa.Utils.hash(card.original_title);
  }

  function cardTitle(card, isTv) {
    return nonEmptyString(isTv ? (card.name || card.title) : (card.title || card.name)) || '';
  }

  // Attaches the saved watch position of `item` (a library entry or a task: season and
  // episode) to the player data; nothing happens when Lampa has no timeline support.
  function addTimeline(data, card, item) {
    try {
      if (Lampa.Timeline && typeof Lampa.Timeline.view === 'function') data.timeline = Lampa.Timeline.view(timelineHash(card, item));
    } catch (e) {}
    return data;
  }

  function playData(card, isTv, item) {
    var title = cardTitle(card, isTv);
    if (isTv && hasEpisode(item)) title += ' ' + episodeCode(item);
    return addTimeline({ title: title, url: item.stream_url }, card, item);
  }

  function stillDownloading(percent) {
    notify(t('still_downloading', { percent: percent }));
  }

  // One menu row: "S01E02 · voice · готово|42%"; parts that are unknown are left out.
  function libraryRow(item, isTv) {
    var parts = [];
    if (isTv && hasEpisode(item)) parts.push(episodeCode(item));
    var voice = nonEmptyString(item.voice_name);
    if (voice) parts.push(voice);
    else if (!parts.length && fileName(item)) parts.push(fileName(item));
    parts.push(isPlayable(item) ? t('card_done') : percentOf(item) + '%');
    return parts.join(' · ');
  }

  // Starts one file; for a show the player also gets every finished episode, in order.
  function playLibraryItem(card, isTv, item, items) {
    Lampa.Player.play(playData(card, isTv, item));
    if (!isTv || !hasEpisode(item) || typeof Lampa.Player.playlist !== 'function') return;
    var playlist = [];
    for (var i = 0; i < items.length; i++) {
      if (isPlayable(items[i]) && hasEpisode(items[i])) playlist.push(playData(card, isTv, items[i]));
    }
    Lampa.Player.playlist(playlist);
  }

  function chooseLibraryItem(card, isTv, rows, items) {
    var controller = currentController();
    var list = [];
    for (var i = 0; i < rows.length; i++) list.push({ title: libraryRow(rows[i], isTv), lnd_item: rows[i] });
    Lampa.Select.show({
      title: cardTitle(card, isTv) || 'DLNA',
      items: list,
      onSelect: function (row) {
        restoreController(controller);
        var item = row && row.lnd_item;
        if (!item) return;
        if (isPlayable(item)) playLibraryItem(card, isTv, item, items);
        else stillDownloading(percentOf(item));
      },
      onBack: function () {
        restoreController(controller);
      }
    });
  }

  function onNasButton(card, isTv, items) {
    var done = [];
    for (var i = 0; i < items.length; i++) {
      if (isPlayable(items[i])) done.push(items[i]);
    }
    if (isTv) chooseLibraryItem(card, isTv, items, items);
    else if (!done.length) stillDownloading(maxPercent(items));
    else if (done.length === 1) playLibraryItem(card, isTv, done[0], items);
    else chooseLibraryItem(card, isTv, done, items);
  }

  // Places the button right after the card's play button. False when the card screen has no
  // button row or already has the button (the event can come twice for one screen).
  function insertCardButton(screen, button) {
    if (screen.find('.' + CARD_BUTTON_CLASS).length) return false;
    var row = screen.find('.full-start-new__buttons').eq(0);
    if (!row.length) row = screen.find('.full-start__buttons').eq(0);
    if (!row.length) return false;
    var play = row.find('.button--play').eq(0);
    if (play.length) play.after(button);
    else row.append(button);
    return true;
  }

  // False once the card screen has been closed: a late answer must not touch it.
  function isAttached(screen) {
    try {
      return screen.closest('body').length > 0;
    } catch (e) {
      return false;
    }
  }

  function showCardButton(screen, card, isTv, answer) {
    if (!isAttached(screen)) return;
    var items = [];
    var list = answer && typeof answer.length === 'number' ? answer : [];
    for (var i = 0; i < list.length; i++) {
      if (isObject(list[i])) items.push(list[i]);
    }
    if (!items.length) return;

    var ready = false;
    for (var j = 0; j < items.length; j++) {
      if (isPlayable(items[j])) ready = true;
    }

    var button = $('<div>').addClass('full-start__button selector ' + CARD_BUTTON_CLASS);
    button.html(ICON_DOWNLOAD);
    button.append($('<span>').text('DLNA · ' + (ready ? t('card_done') : maxPercent(items) + '%')));
    button.on('hover:enter', function () {
      try {
        onNasButton(card, isTv, items);
      } catch (e) {}
    });
    if (!insertCardButton(screen, button)) return;

    // The card took its list of focusable buttons when it was shown; add this late one to it.
    try {
      if (currentController() === 'full_start') Lampa.Controller.collectionAppend(button);
    } catch (e) {}
  }

  function onCardReady(event) {
    var card = event.data && isObject(event.data.movie) ? event.data.movie :
      (event.object && isObject(event.object.card) ? event.object.card : null);
    if (!card || !/^\d+$/.test(String(card.id))) return;
    var screen = event.object.activity.render();
    if (!screen || typeof screen.find !== 'function') return;
    var isTv = isTvCard(card);
    var path = '/api/library?tmdb_id=' + encodeURIComponent(card.id) + '&media_type=' + (isTv ? 'tv' : 'movie');
    request('GET', path, null, function (status, json) {
      try {
        showCardButton(screen, card, isTv, json);
      } catch (e) {}
    }, noop);
  }

  function addCardButton() {
    if (typeof $ !== 'function' || !Lampa.Listener || typeof Lampa.Listener.follow !== 'function') return;
    Lampa.Listener.follow('full', function (event) {
      try {
        if (event && event.type === 'complite') onCardReady(event);
      } catch (e) {}
    });
  }

  function addSettings() {
    var api = Lampa.SettingsApi;
    if (!api || typeof api.addComponent !== 'function' || typeof api.addParam !== 'function') return;
    api.addComponent({ component: 'lnd', name: t('settings_title'), icon: ICON_DOWNLOAD });
    api.addParam({
      component: 'lnd',
      param: { name: 'lnd_menu_enabled', type: 'trigger', default: true },
      field: { name: t('settings_menu') }
    });
    api.addParam({
      component: 'lnd',
      param: { name: 'lnd_server', type: 'input', values: '', default: SERVER, placeholder: SERVER },
      field: { name: t('settings_server') }
    });
  }

  try {
    addTranslations();
  } catch (e) {}
  try {
    addContextMenuItem();
  } catch (e) {}
  try {
    addSettings();
  } catch (e) {}
  try {
    addScreen();
  } catch (e) {}
  try {
    addCardButton();
  } catch (e) {}
  loadDlna();
})();
