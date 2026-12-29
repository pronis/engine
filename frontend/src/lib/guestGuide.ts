/**
 * Text of the guest guide (the Getting started page in guest mode), in both
 * languages. Kept apart from the page so the words can be read and changed
 * without touching the layout. No name, address or account belongs here: the
 * door's address is either set when the app is built or typed by the person.
 */
export type Lang = 'en' | 'fr';
export type TabId = 'guide' | 'technical';

export interface Prompt {
  title: string;
  /** The part in `[brackets]` is the one the reader replaces. */
  text: string;
}

export interface Section {
  id: string;
  title: string;
  paragraphs?: string[];
  /** Ordered steps. */
  steps?: string[];
  bullets?: string[];
  prompts?: Prompt[];
  /** Highlighted line under the section's text. */
  note?: string;
}

export interface GuideText {
  title: string;
  subtitle: string;
  tabs: Record<TabId, string>;
  langLabel: string;
  copy: string;
  copied: string;
  tabIntro: Record<TabId, string>;
  sections: Record<TabId, Section[]>;
}

const EN: GuideText = {
  title: 'Your AI assistant',
  subtitle: 'A short guide to this app: what it is, what it can do, and how to connect your own notes and files.',
  tabs: { guide: 'Guide', technical: 'Technical' },
  langLabel: 'Language',
  copy: 'Copy',
  copied: 'Copied',
  tabIntro: {
    guide: 'Plain words, no jargon. Read it once; come back whenever you want an idea or a step.',
    technical: 'For the curious and for anyone who has to fix something: how the pieces fit, where your words go, and what to check when it stops working.',
  },
  sections: {
    guide: [
      {
        id: 'what',
        title: 'What this app is',
        paragraphs: [
          'This is an AI assistant you chat with, much like the ones you may already know. You can ask it to write, summarise, translate, search the web or think a problem through with you.',
          'The difference is who answers. The AI does not run in a company’s cloud: it runs on a computer that belongs to the person who lent it to you, called the host. Your laptop reaches it through a private, encrypted connection that only people on the host’s list can use.',
        ],
        note: 'The host’s computer keeps a count of how much you used each day, never what you wrote or what it answered.',
      },
      {
        id: 'can',
        title: 'What it can and cannot do',
        bullets: [
          'It can write, rewrite, summarise and translate, read a document you attach to the chat, look at a picture you attach (a photo, a screenshot, a receipt) and, when the host lends it, make one: press Image above the message box and describe it. When the host lets you, it also makes short videos: press Video and describe the scene; a picture you attached, in that message or an earlier one, can be its first frame. A video takes a few minutes.',
          'It can search the web for you.',
          'Once you connect them, it can read your notes, your Gmail, your Google Drive, your calendar and your contacts, and write drafts and new documents for you.',
          'It never sends an email, and it never deletes anything. Every email it writes waits in your Drafts folder until you send it yourself.',
          'It cannot run programs on your laptop or change your files.',
          'It can be wrong, and sound sure of itself. Check every name, figure and date before anything leaves your hands.',
          'You have a daily share. When it is used up, the assistant says so and your share comes back the next day. The host’s own work goes first, so it is sometimes slow.',
        ],
      },
      {
        id: 'prompts',
        title: 'First things to ask',
        paragraphs: ['Copy one, replace the part in [brackets] with your own words, paste it into the chat and press Enter.'],
        prompts: [
          {
            title: 'Grant application',
            text: 'Draft a one-page summary for a grant application to [the funder’s name] from our project notes below: the problem, what we do, and the result we expect. Plain language, no jargon. Our notes: [paste your notes]',
          },
          {
            title: 'Finding funders (uses web search)',
            text: 'Search the web for foundations that fund [our field] in [Belgium]. List each with its next deadline and a link to the call. Mark anything you could not confirm.',
          },
          {
            title: 'Summarising a report',
            text: 'Summarise this report in five points for our board, then give the three figures that matter most: [paste the text]',
          },
          {
            title: 'Comparing two versions',
            text: 'I attached two versions of the same document. What changed between [first file] and [second file]? List what was added, removed and reworded.',
          },
          {
            title: 'Translating',
            text: 'Translate this letter into [English], keeping a warm and formal tone. Point out any sentence you were unsure about: [paste the letter]',
          },
          {
            title: 'Thanking a donor (needs Gmail)',
            text: 'Find the latest email from [the donor’s name] and write a short, warm thank-you reply. Save it as a draft in my Gmail; I will check it and send it myself.',
          },
          {
            title: 'Tidying the inbox (needs Gmail)',
            text: 'Find this week’s newsletters in my inbox and move them to my [Newsletters] folder. Tell me what you moved.',
          },
        ],
      },
      {
        id: 'never',
        title: 'What never to paste',
        paragraphs: [
          'The AI runs on the host’s computer, not in a cloud, but that computer still reads everything you send. Keep these out of the chat, and out of any notes you connect:',
        ],
        bullets: [
          'Records about the people you help: names with case notes, addresses, files, identity documents.',
          'Anyone’s health, religion, ethnic origin, sexual orientation or political opinions. European data-protection law (GDPR, article 9) protects these most strictly.',
          'Passwords, access codes, bank details, and anything covered by a confidentiality agreement.',
        ],
        note: 'If a task needs such a document, remove the names first, or do it without AI.',
      },
      {
        id: 'source',
        title: 'Choosing where the AI comes from',
        paragraphs: [
          'The first time you open the app on a computer, it asks where the AI should come from. There are three choices, and nothing is installed or downloaded until you confirm one.',
          'A friend’s Pronis: the AI runs on a friend’s computer, and your app talks to it. You need their address, which is shown on their Sharing panel and starts with “https”. Either Tailscale is signed in with the account they added, or the address is their website (no port) and you sign in there with Google, with no Tailscale needed. Nothing is downloaded on your computer.',
          'Local Ollama: the AI runs on your own computer. Ollama comes with the app, so there is nothing else to install. The app downloads one model chosen for your computer, which can take several gigabytes.',
          'Your own server: if you already run an OpenAI-compatible server (LM Studio, vLLM, llama.cpp and similar), enter its address and model name.',
          'On an Android phone there is no choice to make: the phone has no AI of its own, so the app asks for your friend’s address the first time you open it. To change it later, open Settings and edit the friend’s Pronis address.',
        ],
      },
      {
        id: 'connect',
        title: 'Connect your notes and files',
        paragraphs: [
          'Everything below is optional, and you can do it any time. Open Data Sources in the left menu: each source is a card with a “+ Add” button. Once a source is connected, the assistant can look things up in it when you ask a question.',
          'Only the parts of your notes that match your question travel to the host’s computer, together with the question. Connect what you are happy for the assistant to read, not everything you own.',
        ],
      },
      {
        id: 'obsidian',
        title: 'Obsidian notes',
        paragraphs: ['If you keep notes in Obsidian, the assistant can read them. It only needs to know where the vault (the folder of your notes) is on your computer.'],
        steps: [
          'In Obsidian, click the name of your vault at the bottom left and choose “Manage vaults”. The folder’s location is shown under the vault’s name. In your file manager, you can also right-click the vault folder and copy its location.',
          'In this app, open Data Sources, find the Obsidian card and click “+ Add”.',
          'Paste the full location into the box. It looks like C:\\Users\\you\\Documents\\MyVault on Windows, /home/you/Documents/MyVault on Linux, or /Users/you/Documents/MyVault on a Mac.',
          'Click Connect and wait while your notes are read. A big vault takes a few minutes, once.',
        ],
        note: 'Only text notes are read (.md and .txt). Pictures, PDFs and hidden folders are skipped. The notes stay on your laptop; only the passages relevant to a question are sent along with it.',
      },
      {
        id: 'google',
        title: 'Google: Gmail, Drive, Calendar, Contacts',
        paragraphs: [
          'This lets the assistant search your mail, read your Docs, look at your calendar and find a contact. You sign in to Google in your own web browser, and your Google login stays on your laptop.',
        ],
        steps: [
          'First, send the host the email address of the Google account you want to use. During this pilot Google only lets listed accounts sign in, so the host has to add yours. Wait for their go-ahead.',
          'In the app, open Data Sources. Gmail, Google Drive, Google Calendar and Google Contacts each have a card. Open the one you want and click “Continue with Google”.',
          'Your browser opens. Choose your account. Google may warn that the app is not verified: that is expected during the pilot, so choose “Advanced” and then “Continue”.',
          'If Google shows a list of boxes, tick only the services you want the assistant to use. It cannot reach the others.',
          'Go back to the app. The card now says it is connected.',
        ],
        note: 'During the pilot, Google asks you to sign in again every 7 days. When the assistant says it cannot reach Google, open the card and sign in again.',
      },
      {
        id: 'paste',
        title: 'Upload or paste',
        paragraphs: ['The Upload / Paste card on the same page adds a single document or a piece of text to what the assistant knows, with nothing to sign in to. It reads .txt, .md, .pdf, .docx and .csv files.'],
      },
      {
        id: 'others',
        title: 'The other cards',
        paragraphs: [
          'Slack, Notion, Outlook, Dropbox, WhatsApp, Granola and the Apple apps appear on the same page, but they were made for people running their own setup: they ask for keys or developer accounts you do not have, or only work on a Mac. Leave them alone. If you need one of them, ask the host.',
        ],
      },
      {
        id: 'update',
        title: 'Updating the app',
        paragraphs: ['When a new version is ready, a banner says so, and Settings → Updates offers it. On a laptop the app installs it itself. On an Android phone one tap downloads it and checks that it is exactly the file that was published (by the host, or on the project’s GitHub releases for the public app), then Android asks you to confirm the install. The first time, Android asks whether this app may install updates: allow it, come back, and tap Update again. A download that does not match is refused and nothing is installed.'],
      },
      {
        id: 'help',
        title: 'If something goes wrong',
        paragraphs: ['Open the Technical tab and read “Cannot reach the AI”. If that does not solve it, write down what you saw and the time, and send it to the host.'],
      },
    ],
    technical: [
      {
        id: 'door',
        title: 'How the app reaches the AI: the door',
        paragraphs: [
          'The model does not run on your laptop. The host runs a small gateway on their computer, called the door, and publishes it on a private Tailscale network, and on their website for people who sign in there. Your app sends its chat requests to the door over an encrypted connection, and the door passes them to the host’s model server. In an app made for one host, the door’s address was set when it was built and you never type it; in the public app you type it once, on first start (or, on a phone, when you open the app).',
          'The door knows who you are from your Tailscale account, or from the Google account you signed in with on the host’s website, and only accepts accounts on the host’s list. Each person has a daily token limit and a daily number of web searches. The host’s own requests go first: while the host is using the model, the door makes you wait or, if the host chose that setting, stops your answer and asks you to retry.',
          'To use it you need either Tailscale signed in with the account that accepted the host’s sharing link, or the host’s website address: the app opens your browser, you sign in with Google and press Allow, and no Tailscale is needed. With Tailscale, the host’s computer should appear in the list of devices (on Linux, run “tailscale status”).',
        ],
      },
      {
        id: 'tools',
        title: 'Which tools run where',
        paragraphs: ['The assistant can only use a fixed list of tools. The app’s own engine runs on your laptop; it calls these:'],
        bullets: [
          'On your laptop: reading an attached document, comparing two versions of one, a calculator, a “think” step, and your connected sources (your Obsidian vault is read from disk here, and your Google sign-in is kept here).',
          'On the host’s computer: the model that writes the answers, and web search, which goes through the host’s own search service via the door. The door also offers read-only access to the pages the host has shared (writing and research methods) and to the web.',
          'In your Google account, through your sign-in: Gmail search, read, move to a label or archive, and write a draft (no sending, no deleting, no new labels). Drive, Docs, Calendar and Contacts can be read; a few writes are allowed, none of which can delete: save a new Doc, add to or replace one passage in a Doc, move a file to an “Assistant bin” folder, add a calendar event with no guests.',
          'Nowhere: there is no shell, and nothing can write files on your laptop.',
        ],
        note: 'After the assistant reads something from outside (an email, a shared Doc, a web page), it asks you in an Approvals panel before any step that could carry text to someone else. Approve only what you asked for.',
      },
      {
        id: 'data',
        title: 'What leaves your laptop, and what the host keeps',
        bullets: [
          'Leaves your laptop: your messages, the pictures you attach, the passages of attached documents, notes or emails that the assistant retrieves to answer, and the words of a web search. All of it travels encrypted to the host’s computer.',
          'Stays on your laptop: your files, your Obsidian vault, and your Google sign-in. The host never receives your Google password or token.',
          'The host’s computer keeps the number of tokens you used each day and how many searches you ran, never the words. The door writes no log line per request, and the search service runs with its logging off.',
          'What remains: while an answer is written, and for a while after, your conversation sits in the memory of the host’s computer, because the model needs it. So the honest statement is “nothing on the host’s computer records it”, not “the host cannot look”. Keep to the list in “What never to paste” in the Guide tab.',
        ],
      },
      {
        id: 'google-tech',
        title: 'Google sign-in during the pilot',
        bullets: [
          'The sign-in runs in your own browser, using a Google app owned by the host and set to “testing” mode.',
          'Because of that mode, the host must add your Google account as a test user before you can sign in, and Google shows an “unverified app” warning.',
          'Google ends a testing-mode sign-in after 7 days, so you reconnect every week. Open the source’s card in Data Sources and sign in again.',
          'If you get an “access blocked” or “not a test user” page, your account is not on the host’s test list yet. Send the host the exact address.',
        ],
      },
      {
        id: 'obsidian-tech',
        title: 'The Obsidian connector',
        bullets: [
          'It reads the vault folder you typed on the Data Sources page, directly from your disk.',
          'It indexes .md, .markdown and .txt files, and skips the .obsidian, .git and .trash folders.',
          'The index is built and kept on your laptop. Text retrieved from it for a question is placed in the prompt that goes to the host’s model.',
          'Changed or new notes are picked up on the next sync, which you can start from the card.',
        ],
      },
      {
        id: 'advanced',
        title: 'Advanced pages',
        paragraphs: [
          'Settings has a “Show advanced pages” switch. It brings back the Agents and Cockpit pages, which are meant for experienced users and are left out here to keep the app simple. The assistant is meant to use only the tools listed above; if you are not sure what an advanced page does, ask the host first.',
        ],
      },
      {
        id: 'trouble',
        title: 'Cannot reach the AI',
        paragraphs: ['Go through these in order and stop at the first that explains it:'],
        steps: [
          'Does the app say your friend’s Pronis has a website, or that you are signed out? Press Sign in with Google and finish in your browser. Using Tailscale instead: is it running and signed in? On Windows, click the Tailscale icon near the clock; on Linux run “tailscale status”. If it says you are logged out, sign in with the account that accepted the host’s link (on Linux, “sudo tailscale up”).',
          'Is the host’s computer in the list of devices? If not, the sharing link was not accepted, or it was accepted with a different account from the one on this laptop.',
          'Is the host’s computer on? It may be off, asleep, or busy with the host’s own work. Try again later.',
          'Does the app mention a daily limit? Your share for today is used and comes back tomorrow. A web search that no longer works also means a daily limit, or the host’s computer being off.',
          'Is your account on the host’s list? If the computer shows in Tailscale but the app is still refused, send the host the email address of your Tailscale account (or, with the website, the Google address you signed in with).',
          'Does Google say it cannot connect? Reconnect: it has probably been 7 days.',
        ],
        note: 'Still stuck: write down what the app said and the time, and send it to the host.',
      },
    ],
  },
};

const FR: GuideText = {
  title: 'Votre assistant d’IA',
  subtitle: 'Un court guide de cette application : ce que c’est, ce qu’elle sait faire, et comment y brancher vos notes et vos fichiers.',
  tabs: { guide: 'Guide', technical: 'Technique' },
  langLabel: 'Langue',
  copy: 'Copier',
  copied: 'Copié',
  tabIntro: {
    guide: 'En mots simples, sans jargon. Lisez-le une fois ; revenez-y quand il vous faut une idée ou une étape.',
    technical: 'Pour les curieux et pour qui doit réparer quelque chose : comment les pièces s’assemblent, où vont vos mots, et quoi vérifier quand ça ne marche plus.',
  },
  sections: {
    guide: [
      {
        id: 'what',
        title: 'Ce qu’est cette application',
        paragraphs: [
          'C’est un assistant d’IA avec lequel vous discutez, comme ceux que vous connaissez peut-être déjà. Vous pouvez lui demander de rédiger, résumer, traduire, chercher sur le web ou réfléchir à un problème avec vous.',
          'La différence, c’est qui répond. L’IA ne tourne pas dans le cloud d’une entreprise : elle tourne sur l’ordinateur de la personne qui vous la prête, l’hôte. Votre portable l’atteint par une connexion privée et chiffrée que seules les personnes de la liste de l’hôte peuvent utiliser.',
        ],
        note: 'L’ordinateur de l’hôte garde un compte de ce que vous avez utilisé chaque jour, jamais ce que vous avez écrit ni ce qu’il a répondu.',
      },
      {
        id: 'can',
        title: 'Ce qu’elle sait faire, et ce qu’elle ne fait pas',
        bullets: [
          'Elle rédige, reformule, résume et traduit, elle lit un document que vous joignez à la discussion, regarde une image que vous joignez (une photo, une capture d’écran, un ticket) et, quand l’hôte le permet, en crée une : appuyez sur Image au-dessus de la zone de message et décrivez-la. Quand l’hôte le permet, elle fait aussi de courtes vidéos : appuyez sur Video et décrivez la scène ; une image que vous avez jointe, dans ce message ou un précédent, peut en être la première image. Une vidéo prend quelques minutes.',
          'Elle peut chercher sur le web pour vous.',
          'Une fois branchés, elle peut lire vos notes, votre Gmail, votre Google Drive, votre agenda et vos contacts, et écrire des brouillons et de nouveaux documents.',
          'Elle n’envoie jamais d’e-mail et ne supprime jamais rien. Chaque e-mail qu’elle écrit attend dans vos Brouillons jusqu’à ce que vous l’envoyiez vous-même.',
          'Elle ne peut pas lancer de programmes sur votre portable ni modifier vos fichiers.',
          'Elle peut se tromper, et avec aplomb. Vérifiez chaque nom, chiffre et date avant que quoi que ce soit parte.',
          'Vous avez une part quotidienne. Quand elle est épuisée, l’assistant le dit et elle revient le lendemain. Le travail de l’hôte passe en premier : c’est parfois lent.',
        ],
      },
      {
        id: 'prompts',
        title: 'Premières demandes',
        paragraphs: ['Copiez-en une, remplacez la partie entre [crochets] par vos propres mots, collez-la dans la discussion et appuyez sur Entrée.'],
        prompts: [
          {
            title: 'Demande de subvention',
            text: 'Rédige un résumé d’une page pour une demande de subvention auprès de [nom du bailleur], à partir des notes de notre projet ci-dessous : le problème, ce que nous faisons, le résultat attendu. Langage simple, sans jargon. Nos notes : [collez vos notes]',
          },
          {
            title: 'Trouver des bailleurs (utilise la recherche web)',
            text: 'Cherche sur le web des fondations qui financent [notre domaine] en [Belgique]. Donne pour chacune la prochaine date limite et le lien vers l’appel. Signale ce que tu n’as pas pu vérifier.',
          },
          {
            title: 'Résumer un rapport',
            text: 'Résume ce rapport en cinq points pour notre conseil d’administration, puis donne les trois chiffres les plus importants : [collez le texte]',
          },
          {
            title: 'Comparer deux versions',
            text: 'J’ai joint deux versions du même document. Qu’est-ce qui a changé entre [premier fichier] et [deuxième fichier] ? Liste ce qui a été ajouté, supprimé et reformulé.',
          },
          {
            title: 'Traduire',
            text: 'Traduis cette lettre en [anglais], sur un ton chaleureux et formel. Signale les phrases dont tu n’es pas sûr : [collez la lettre]',
          },
          {
            title: 'Remercier un donateur (demande Gmail)',
            text: 'Trouve le dernier e-mail de [nom du donateur] et rédige une réponse de remerciement courte et chaleureuse. Enregistre-la comme brouillon dans mon Gmail ; je la relirai et l’enverrai moi-même.',
          },
          {
            title: 'Ranger la boîte de réception (demande Gmail)',
            text: 'Trouve les newsletters de cette semaine dans ma boîte de réception et range-les dans mon dossier [Newsletters]. Dis-moi ce que tu as déplacé.',
          },
        ],
      },
      {
        id: 'never',
        title: 'Ce qu’il ne faut jamais coller',
        paragraphs: [
          'L’IA tourne sur l’ordinateur de l’hôte, pas dans un cloud, mais cet ordinateur lit quand même tout ce que vous envoyez. N’y mettez pas, ni dans la discussion ni dans les notes que vous branchez :',
        ],
        bullets: [
          'Les dossiers des personnes que vous aidez : noms avec notes de cas, adresses, fichiers, pièces d’identité.',
          'La santé, la religion, l’origine ethnique, l’orientation sexuelle ou les opinions politiques de quiconque. Le droit européen de la protection des données (RGPD, article 9) les protège le plus strictement.',
          'Les mots de passe, codes d’accès, coordonnées bancaires, et tout ce qui est couvert par un accord de confidentialité.',
        ],
        note: 'Si une tâche demande un tel document, retirez d’abord les noms, ou faites-la sans IA.',
      },
      {
        id: 'source',
        title: 'Choisir d’où vient l’IA',
        paragraphs: [
          'La première fois que vous ouvrez l’application sur un ordinateur, elle demande d’où l’IA doit venir. Il y a trois choix, et rien n’est installé ni téléchargé avant que vous en confirmiez un.',
          'Le Pronis d’un ami : l’IA tourne sur l’ordinateur d’un ami et votre application lui parle. Il vous faut son adresse, affichée sur son panneau de partage (Sharing) et qui commence par « https ». Soit Tailscale est connecté avec le compte qu’il a ajouté, soit l’adresse est celle de son site web (sans port) et vous vous y connectez avec Google, sans Tailscale. Rien n’est téléchargé sur votre ordinateur.',
          'Ollama en local : l’IA tourne sur votre propre ordinateur. Ollama est fourni avec l’application, il n’y a donc rien d’autre à installer. L’application télécharge un modèle choisi pour votre ordinateur, ce qui peut représenter plusieurs gigaoctets.',
          'Votre propre serveur : si vous faites déjà tourner un serveur compatible OpenAI (LM Studio, vLLM, llama.cpp et autres), indiquez son adresse et le nom du modèle.',
          'Sur un téléphone Android, il n’y a rien à choisir : le téléphone n’a pas d’IA propre, donc l’application demande l’adresse de votre ami à la première ouverture. Pour la changer plus tard, ouvrez les réglages et modifiez l’adresse du Pronis de votre ami.',
        ],
      },
      {
        id: 'connect',
        title: 'Brancher vos notes et vos fichiers',
        paragraphs: [
          'Tout ce qui suit est facultatif, et vous pouvez le faire quand vous voulez. Ouvrez Data Sources dans le menu de gauche : chaque source est une carte avec un bouton « + Add ». Une fois la source branchée, l’assistant peut y chercher des réponses quand vous posez une question.',
          'Seuls les passages de vos notes qui correspondent à votre question voyagent vers l’ordinateur de l’hôte, avec la question. Branchez ce que vous acceptez de laisser lire, pas tout ce que vous possédez.',
        ],
      },
      {
        id: 'obsidian',
        title: 'Notes Obsidian',
        paragraphs: ['Si vous tenez vos notes dans Obsidian, l’assistant peut les lire. Il lui suffit de savoir où se trouve le coffre (le dossier de vos notes) sur votre ordinateur.'],
        steps: [
          'Dans Obsidian, cliquez sur le nom de votre coffre en bas à gauche et choisissez « Gérer les coffres ». L’emplacement du dossier est affiché sous le nom du coffre. Dans votre gestionnaire de fichiers, vous pouvez aussi faire un clic droit sur le dossier et copier son emplacement.',
          'Dans cette application, ouvrez Data Sources, trouvez la carte Obsidian et cliquez sur « + Add ».',
          'Collez l’emplacement complet dans la zone. Il ressemble à C:\\Users\\vous\\Documents\\MonCoffre sous Windows, /home/vous/Documents/MonCoffre sous Linux, ou /Users/vous/Documents/MonCoffre sur un Mac.',
          'Cliquez sur Connect et patientez pendant la lecture de vos notes. Un gros coffre prend quelques minutes, une seule fois.',
        ],
        note: 'Seules les notes en texte sont lues (.md et .txt). Les images, les PDF et les dossiers cachés sont ignorés. Les notes restent sur votre portable ; seuls les passages utiles à une question partent avec elle.',
      },
      {
        id: 'google',
        title: 'Google : Gmail, Drive, Agenda, Contacts',
        paragraphs: [
          'Cela permet à l’assistant de chercher dans vos e-mails, lire vos Docs, consulter votre agenda et retrouver un contact. Vous vous connectez à Google dans votre propre navigateur, et votre connexion Google reste sur votre portable.',
        ],
        steps: [
          'D’abord, envoyez à l’hôte l’adresse e-mail du compte Google à utiliser. Pendant ce projet pilote, Google ne laisse entrer que les comptes d’une liste : l’hôte doit ajouter le vôtre. Attendez son feu vert.',
          'Dans l’application, ouvrez Data Sources. Gmail, Google Drive, Google Calendar et Google Contacts ont chacun une carte. Ouvrez celle que vous voulez et cliquez sur « Continue with Google ».',
          'Votre navigateur s’ouvre. Choisissez votre compte. Google peut avertir que l’application n’est pas validée : c’est normal pendant le pilote, choisissez « Avancé » puis « Continuer ».',
          'Si Google affiche une liste de cases, cochez seulement les services que l’assistant peut utiliser. Il ne peut pas atteindre les autres.',
          'Revenez à l’application. La carte indique maintenant qu’elle est connectée.',
        ],
        note: 'Pendant le pilote, Google vous demande de vous reconnecter tous les 7 jours. Quand l’assistant dit qu’il ne joint plus Google, ouvrez la carte et reconnectez-vous.',
      },
      {
        id: 'paste',
        title: 'Envoyer ou coller',
        paragraphs: ['La carte Upload / Paste, sur la même page, ajoute un seul document ou un bout de texte à ce que l’assistant connaît, sans rien à connecter. Elle lit les fichiers .txt, .md, .pdf, .docx et .csv.'],
      },
      {
        id: 'others',
        title: 'Les autres cartes',
        paragraphs: [
          'Slack, Notion, Outlook, Dropbox, WhatsApp, Granola et les applications Apple figurent sur la même page, mais elles ont été faites pour des personnes qui gèrent leur propre installation : elles demandent des clés ou des comptes de développeur que vous n’avez pas, ou ne marchent que sur un Mac. Laissez-les de côté. Si vous en avez besoin d’une, demandez à l’hôte.',
        ],
      },
      {
        id: 'update',
        title: 'Mettre l’application à jour',
        paragraphs: ['Quand une nouvelle version est prête, un bandeau l’annonce et les réglages la proposent. Sur un ordinateur portable, l’application l’installe elle-même. Sur un téléphone Android, un toucher la télécharge et vérifie que c’est exactement le fichier publié (par l’hôte, ou sur les versions GitHub du projet pour l’application publique), puis Android vous demande de confirmer l’installation. La première fois, Android demande si cette application peut installer des mises à jour : autorisez-la, revenez et touchez à nouveau le bouton de mise à jour. Un téléchargement qui ne correspond pas est refusé et rien n’est installé.'],
      },
      {
        id: 'help',
        title: 'Si quelque chose ne marche pas',
        paragraphs: ['Ouvrez l’onglet Technique et lisez « Impossible de joindre l’IA ». Si cela ne règle rien, notez ce que vous avez vu et l’heure, et envoyez-le à l’hôte.'],
      },
    ],
    technical: [
      {
        id: 'door',
        title: 'Comment l’application joint l’IA : la porte',
        paragraphs: [
          'Le modèle ne tourne pas sur votre portable. L’hôte fait tourner une petite passerelle sur son ordinateur, la porte, publiée sur un réseau privé Tailscale, et sur son site web pour ceux qui s’y connectent. Votre application envoie ses demandes de discussion à la porte par une connexion chiffrée, et la porte les transmet au serveur de modèle de l’hôte. Dans une application faite pour un hôte, l’adresse de la porte a été fixée à la construction et vous ne la tapez jamais ; dans l’application publique, vous la tapez une fois, au premier démarrage (ou, sur téléphone, à l’ouverture).',
          'La porte vous reconnaît par votre compte Tailscale, ou par le compte Google avec lequel vous vous êtes connecté sur le site de l’hôte, et n’accepte que les comptes de la liste de l’hôte. Chaque personne a une limite quotidienne de jetons et un nombre quotidien de recherches web. Les demandes de l’hôte passent d’abord : tant que l’hôte utilise le modèle, la porte vous fait attendre ou, si l’hôte a choisi ce réglage, interrompt votre réponse et vous demande de réessayer.',
          'Pour l’utiliser, il faut soit Tailscale connecté avec le compte qui a accepté le lien de partage de l’hôte, soit l’adresse du site web de l’hôte : l’application ouvre votre navigateur, vous vous connectez avec Google et appuyez sur Autoriser, sans Tailscale. Avec Tailscale, l’ordinateur de l’hôte doit figurer dans la liste des appareils (sous Linux, lancez « tailscale status »).',
        ],
      },
      {
        id: 'tools',
        title: 'Quels outils tournent où',
        paragraphs: ['L’assistant ne peut utiliser qu’une liste fixe d’outils. Le moteur de l’application tourne sur votre portable ; il appelle ceux-ci :'],
        bullets: [
          'Sur votre portable : la lecture d’un document joint, la comparaison de deux versions d’un document, une calculatrice, une étape de « réflexion », et vos sources branchées (votre coffre Obsidian est lu sur le disque ici, et votre connexion Google est gardée ici).',
          'Sur l’ordinateur de l’hôte : le modèle qui écrit les réponses, et la recherche web, qui passe par le service de recherche de l’hôte via la porte. La porte donne aussi un accès en lecture seule aux pages que l’hôte a partagées (méthodes d’écriture et de recherche) et au web.',
          'Dans votre compte Google, via votre connexion : Gmail permet de chercher, lire, déplacer vers un libellé ou archiver, et écrire un brouillon (pas d’envoi, pas de suppression, pas de nouveau libellé). Drive, Docs, Agenda et Contacts se lisent ; quelques écritures sont permises, aucune ne supprime : enregistrer un nouveau Doc, ajouter à un Doc ou y remplacer un passage, déplacer un fichier dans un dossier « Assistant bin », ajouter un événement sans invités.',
          'Nulle part : il n’y a pas de ligne de commande, et rien ne peut écrire de fichier sur votre portable.',
        ],
        note: 'Après avoir lu quelque chose venu de l’extérieur (un e-mail, un Doc partagé, une page web), l’assistant vous demande, dans un panneau Approvals, avant toute étape qui pourrait faire sortir du texte vers quelqu’un d’autre. N’approuvez que ce que vous avez demandé.',
      },
      {
        id: 'data',
        title: 'Ce qui quitte votre portable, et ce que l’hôte garde',
        bullets: [
          'Quitte votre portable : vos messages, les images que vous joignez, les passages de documents joints, de notes ou d’e-mails que l’assistant récupère pour répondre, et les mots d’une recherche web. Tout voyage chiffré vers l’ordinateur de l’hôte.',
          'Reste sur votre portable : vos fichiers, votre coffre Obsidian et votre connexion Google. L’hôte ne reçoit jamais votre mot de passe ni votre jeton Google.',
          'L’ordinateur de l’hôte garde le nombre de jetons que vous avez utilisés chaque jour et le nombre de recherches, jamais les mots. La porte n’écrit aucune ligne de journal par requête, et le service de recherche tourne sans journal.',
          'Ce qui reste : pendant qu’une réponse s’écrit, et un moment après, votre conversation est dans la mémoire de l’ordinateur de l’hôte, parce que le modèle en a besoin. L’affirmation honnête est donc « rien sur l’ordinateur de l’hôte ne l’enregistre », pas « l’hôte ne peut pas regarder ». Respectez la liste « Ce qu’il ne faut jamais coller » de l’onglet Guide.',
        ],
      },
      {
        id: 'google-tech',
        title: 'La connexion Google pendant le pilote',
        bullets: [
          'La connexion se fait dans votre propre navigateur, avec une application Google appartenant à l’hôte et réglée en mode « test ».',
          'À cause de ce mode, l’hôte doit ajouter votre compte Google comme testeur avant que vous puissiez vous connecter, et Google affiche un avertissement « application non validée ».',
          'Google met fin à une connexion en mode test après 7 jours : vous vous reconnectez chaque semaine. Ouvrez la carte de la source dans Data Sources et reconnectez-vous.',
          'Si vous voyez une page « accès bloqué » ou « pas un testeur », votre compte n’est pas encore sur la liste de test de l’hôte. Envoyez-lui l’adresse exacte.',
        ],
      },
      {
        id: 'obsidian-tech',
        title: 'Le connecteur Obsidian',
        bullets: [
          'Il lit le dossier de coffre saisi sur la page Data Sources, directement sur votre disque.',
          'Il indexe les fichiers .md, .markdown et .txt, et ignore les dossiers .obsidian, .git et .trash.',
          'L’index est construit et gardé sur votre portable. Le texte qui en est tiré pour une question est placé dans la requête envoyée au modèle de l’hôte.',
          'Les notes modifiées ou nouvelles sont reprises à la synchronisation suivante, que vous pouvez lancer depuis la carte.',
        ],
      },
      {
        id: 'advanced',
        title: 'Pages avancées',
        paragraphs: [
          'Les réglages (Settings) ont un interrupteur « Show advanced pages ». Il ramène les pages Agents et Cockpit, destinées aux utilisateurs expérimentés et laissées de côté ici pour garder l’application simple. L’assistant est censé n’utiliser que les outils listés plus haut ; si vous ne savez pas ce que fait une page avancée, demandez d’abord à l’hôte.',
        ],
      },
      {
        id: 'trouble',
        title: 'Impossible de joindre l’IA',
        paragraphs: ['Passez ces points dans l’ordre et arrêtez-vous au premier qui explique le problème :'],
        steps: [
          'L’application indique-t-elle que le Pronis de votre ami a un site web, ou que vous êtes déconnecté ? Appuyez sur Se connecter et terminez dans votre navigateur. Avec Tailscale : tourne-t-il et est-il connecté ? Sous Windows, cliquez sur l’icône Tailscale près de l’horloge ; sous Linux, lancez « tailscale status ». S’il indique que vous êtes déconnecté, connectez-vous avec le compte qui a accepté le lien de l’hôte (sous Linux, « sudo tailscale up »).',
          'L’ordinateur de l’hôte est-il dans la liste des appareils ? Sinon, le lien de partage n’a pas été accepté, ou il l’a été avec un autre compte que celui de ce portable.',
          'L’ordinateur de l’hôte est-il allumé ? Il peut être éteint, en veille ou occupé par le travail de l’hôte. Réessayez plus tard.',
          'L’application parle-t-elle d’une limite quotidienne ? Votre part du jour est utilisée et revient demain. Une recherche web qui ne marche plus signale aussi une limite quotidienne, ou l’ordinateur de l’hôte éteint.',
          'Votre compte est-il sur la liste de l’hôte ? Si l’ordinateur apparaît dans Tailscale mais que l’application est refusée, envoyez à l’hôte l’adresse e-mail de votre compte Tailscale (ou, avec le site web, l’adresse Google utilisée).',
          'Google dit-il qu’il ne peut pas se connecter ? Reconnectez-vous : cela fait probablement 7 jours.',
        ],
        note: 'Toujours bloqué : notez ce que l’application a dit et l’heure, et envoyez-le à l’hôte.',
      },
    ],
  },
};

export const GUIDE_TEXT: Record<Lang, GuideText> = { en: EN, fr: FR };

/**
 * What the website says in place of the app's Tailscale wording: its guests sign in with Google and
 * never choose a source or type an address. `trouble` replaces steps 0 (Tailscale running), 4 (account
 * on the list) and drops step 1 (device list) of the "Cannot reach the AI" list.
 */
interface WebApp {
  subtitle: string;
  whatReach: [string, string];
  whatNote: string;
  canNotes: [string, string];
  neverNotes: [string, string];
  connect: Section;
  google: Section;
  tools: Section;
  googleAgain: [string, string];
}

const WEB_WORDS: Record<Lang, { door: string[]; troubleSignIn: string; troubleList: string; provenance: Section; data: Section; app: WebApp }> = {
  en: {
    door: [
      'The model does not run on your device. The host runs a small gateway on their computer, called the door, and this page sends its chat requests to it over an encrypted connection, which the door passes to the host’s model server. The door’s address is set in this page, so you never type it.',
      'The door knows who you are from the Google account you signed in with, and only accepts addresses on the host’s list. Each person has a daily token limit and a daily number of web searches. The host’s own requests go first: while the host is using the model, the door makes you wait or, if the host chose that setting, stops your answer and asks you to retry.',
      'To use it you sign in with Google when the page opens, with the address the host added. If your sign-in expires, reload the page to sign in again.',
    ],
    troubleSignIn: 'Does the page say you are signed out? Your sign-in has expired: reload the page and sign in again with Google.',
    troubleList: 'Is your Google address on the host’s list? If you can sign in but the app is still refused, send the host the Google address you signed in with.',
    provenance: {
      id: 'provenance',
      title: 'What runs here and where your data is kept',
      paragraphs: [
        'The code behind this site is open source (Apache 2.0), so anyone can read it. The assistant and this web page are at github.com/pronis/engine, the door that checks who you are is at github.com/pronis/context, and the setup, including the web server and the sign-in settings, is at github.com/pronis/pronis.',
        'The commit this site was built from is shown in Settings. Anyone can rebuild that commit and compare the result with the files your browser received: the script scripts/verify-website.sh in github.com/pronis/engine does exactly that and ends with MATCH or DIFFERENT. This proves the page your browser runs. It cannot prove what the server does: the person running this computer controls it, so you are trusting them.',
      ],
      bullets: [
        'Your chat list is kept in your own browser.',
        'What you send is processed on the host’s own computers at their home, a laptop and a small AI box on their home network, not by a cloud AI company.',
        'Your space on that laptop keeps what the assistant needs: its memory, its log of each run, and any Google account you connect. The person running it could technically read it. It is not copied anywhere else.',
        'Web searches go out through the host’s search service to public search engines.',
        'Signing in tells Google that you signed in to this site.',
      ],
    },
    data: {
      id: 'data',
      title: 'What leaves your device, and what the host keeps',
      bullets: [
        'Your assistant runs on the host’s laptop, in its own sandboxed folder for your login. That folder holds the assistant’s memory, a log of each run, which includes your messages, and any Google account you connect. The host could technically read it.',
        'Your chat list is kept in your own browser.',
        'Each message goes to a model box on the host’s home network to be answered. Nothing goes to a cloud AI provider.',
        'Files you drag in are sent to the host’s laptop.',
        'Web searches go out through the host’s search service to public search engines.',
        'Google sees each sign-in.',
        'This site cannot prove what the server runs, only what code your browser received (see “What runs here and where your data is kept” in the Guide tab). Keep to the list in “What never to paste” in the Guide tab.',
      ],
    },
    app: {
      subtitle: 'A short guide to this app: what it is, what it can do, and how to connect your Google account.',
      whatReach: ['Your laptop reaches it', 'Your browser reaches it'],
      whatNote: 'The host’s computer keeps a count of how much you used each day, and a log of each run of your assistant, which includes your messages. See “What leaves your device, and what the host keeps” in the Technical tab.',
      canNotes: ['read your notes, your Gmail', 'read your Gmail'],
      neverNotes: ['and out of any notes you connect:', 'and out of anything you connect:'],
      connect: {
        id: 'connect',
        title: 'Connect your Google account and add files',
        paragraphs: [
          'Everything below is optional, and you can do it any time. There is no Data Sources page on the website: your assistant can read your Gmail, Drive, Calendar and Contacts once you connect Google, and a file you attach to the chat or drag into the page is sent along with your message.',
          'Only the parts of your mail, files and calendar that match your question travel to the host’s computer, together with the question. Connect what you are happy for the assistant to read, not everything you own. The website cannot read your own files or notes unless you pick or drag them in.',
        ],
      },
      google: {
        id: 'google',
        title: 'Google: Gmail, Drive, Calendar, Contacts',
        paragraphs: [
          'This lets the assistant search your mail, read your Docs, look at your calendar and find a contact. You agree once on a Google page in your own browser. Your Google connection is kept by the host’s computer, in the folder that is yours alone, because that is where the assistant runs.',
        ],
        steps: [
          'First, send the host the email address of the Google account you want to use, if it is not the one you signed in with. During this pilot Google only lets listed accounts in, so the host has to add it. Wait for their go-ahead.',
          'Open Settings and, in the Google section, press “Connect Google”. The empty chat has the same button.',
          'Google opens in your browser. Choose your account. Google may warn that the app is not verified: that is expected during the pilot, so choose “Advanced” and then “Continue”.',
          'If Google shows a list of boxes, tick only the services you want the assistant to use. It cannot reach the others.',
          'Come back to this page. Settings now says Google is connected.',
        ],
        note: 'During the pilot, Google asks you to connect again every 7 days. When the assistant says it cannot reach Google, press “Connect Google” again.',
      },
      tools: {
        id: 'tools',
        title: 'Which tools run where',
        paragraphs: ['The assistant can only use a fixed list of tools. On the website it runs on the host’s laptop, in its own sandboxed folder for your login, and it calls these:'],
        bullets: [
          'On the host’s laptop, in your folder: reading an attached document, comparing two versions of one, a calculator, a “think” step, and your Google connection, which is kept there. Your browser cannot reach your own files except the ones you pick or drag in.',
          'On the host’s computers: the model that writes the answers, and web search, which goes through the host’s own search service via the door. The door also offers read-only access to the pages the host has shared (writing and research methods) and to the web.',
          'In your Google account, through your connection: Gmail search, read, move to a label or archive, and write a draft (no sending, no deleting, no new labels). Drive, Docs, Calendar and Contacts can be read; a few writes are allowed, none of which can delete: save a new Doc, add to or replace one passage in a Doc, move a file to an “Assistant bin” folder, add a calendar event with no guests.',
          'Nowhere: there is no shell, and nothing can change files on your own device. There is no way to read an Obsidian vault from the website; the desktop guest app runs its tools on your own computer.',
        ],
        note: 'After the assistant reads something from outside (an email, a shared Doc, a web page), it asks you in an Approvals panel before any step that could carry text to someone else. Approve only what you asked for.',
      },
      googleAgain: ['Open the source’s card in Data Sources and sign in again.', 'Open Settings and press “Connect Google” again.'],
    },
  },
  fr: {
    door: [
      'Le modèle ne tourne pas sur votre appareil. L’hôte fait tourner une petite passerelle sur son ordinateur, la porte ; cette page lui envoie ses demandes de discussion par une connexion chiffrée, et la porte les transmet au serveur de modèle de l’hôte. L’adresse de la porte est fixée dans cette page : vous ne la tapez jamais.',
      'La porte vous reconnaît par le compte Google avec lequel vous vous êtes connecté et n’accepte que les adresses de la liste de l’hôte. Chaque personne a une limite quotidienne de jetons et un nombre quotidien de recherches web. Les demandes de l’hôte passent d’abord : tant que l’hôte utilise le modèle, la porte vous fait attendre ou, si l’hôte a choisi ce réglage, interrompt votre réponse et vous demande de réessayer.',
      'Pour l’utiliser, vous vous connectez avec Google à l’ouverture de la page, avec l’adresse que l’hôte a ajoutée. Si votre connexion expire, rechargez la page pour vous reconnecter.',
    ],
    troubleSignIn: 'La page dit-elle que vous êtes déconnecté ? Votre connexion a expiré : rechargez la page et reconnectez-vous avec Google.',
    troubleList: 'Votre adresse Google est-elle sur la liste de l’hôte ? Si vous pouvez vous connecter mais que l’application est refusée, envoyez à l’hôte l’adresse Google avec laquelle vous vous êtes connecté.',
    provenance: {
      id: 'provenance',
      title: 'Ce qui tourne ici et où vos données sont gardées',
      paragraphs: [
        'Le code de ce site est open source (Apache 2.0) : n’importe qui peut le lire. L’assistant et cette page web sont sur github.com/pronis/engine, la porte qui vérifie qui vous êtes sur github.com/pronis/context, et l’installation, y compris le serveur web et les réglages de connexion, sur github.com/pronis/pronis.',
        'Le commit à partir duquel ce site a été construit est indiqué dans les Réglages. N’importe qui peut reconstruire ce commit et comparer le résultat aux fichiers reçus par votre navigateur : le script scripts/verify-website.sh de github.com/pronis/engine le fait et se termine par MATCH ou DIFFERENT. Cela prouve la page que votre navigateur exécute. Cela ne prouve pas ce que fait le serveur : la personne qui fait tourner cet ordinateur le contrôle, vous lui faites donc confiance.',
      ],
      bullets: [
        'Votre liste de discussions est gardée dans votre propre navigateur.',
        'Ce que vous envoyez est traité sur les ordinateurs de l’hôte, chez lui, un portable et un petit boîtier d’IA sur son réseau domestique, et non par une entreprise d’IA dans le cloud.',
        'Votre espace sur ce portable garde ce dont l’assistant a besoin : sa mémoire, le journal de chacune de ses exécutions et le compte Google que vous connectez. La personne qui le fait tourner pourrait techniquement le lire. Il n’est copié nulle part ailleurs.',
        'Les recherches web passent par le service de recherche de l’hôte vers des moteurs de recherche publics.',
        'Se connecter indique à Google que vous vous êtes connecté à ce site.',
      ],
    },
    data: {
      id: 'data',
      title: 'Ce qui quitte votre appareil, et ce que l’hôte garde',
      bullets: [
        'Votre assistant tourne sur le portable de l’hôte, dans un dossier isolé qui est le sien pour votre connexion. Ce dossier garde la mémoire de l’assistant, un journal de chaque exécution, qui contient vos messages, et le compte Google que vous connectez. L’hôte pourrait techniquement le lire.',
        'Votre liste de discussions est gardée dans votre propre navigateur.',
        'Chaque message part vers un boîtier de modèle sur le réseau domestique de l’hôte pour recevoir une réponse. Rien ne part vers un fournisseur d’IA dans le cloud.',
        'Les fichiers que vous glissez dans la page sont envoyés au portable de l’hôte.',
        'Les recherches web passent par le service de recherche de l’hôte vers des moteurs de recherche publics.',
        'Google voit chaque connexion.',
        'Ce site ne peut pas prouver ce que le serveur exécute, seulement le code que votre navigateur a reçu (voir « Ce qui tourne ici et où vos données sont gardées » dans l’onglet Guide). Respectez la liste « Ce qu’il ne faut jamais coller » de l’onglet Guide.',
      ],
    },
    app: {
      subtitle: 'Un court guide de cette application : ce que c’est, ce qu’elle sait faire, et comment y connecter votre compte Google.',
      whatReach: ['Votre portable l’atteint', 'Votre navigateur l’atteint'],
      whatNote: 'L’ordinateur de l’hôte garde un compte de ce que vous avez utilisé chaque jour, et un journal de chaque exécution de votre assistant, qui contient vos messages. Voir « Ce qui quitte votre appareil, et ce que l’hôte garde » dans l’onglet Technique.',
      canNotes: ['lire vos notes, votre Gmail', 'lire votre Gmail'],
      neverNotes: ['ni dans les notes que vous branchez :', 'ni dans ce que vous branchez :'],
      connect: {
        id: 'connect',
        title: 'Connecter votre compte Google et ajouter des fichiers',
        paragraphs: [
          'Tout ce qui suit est facultatif, et vous pouvez le faire quand vous voulez. Le site n’a pas de page Data Sources : votre assistant peut lire votre Gmail, votre Drive, votre agenda et vos contacts une fois Google connecté, et un fichier que vous joignez à la discussion ou glissez dans la page part avec votre message.',
          'Seuls les passages de vos e-mails, fichiers et agenda qui correspondent à votre question voyagent vers l’ordinateur de l’hôte, avec la question. Branchez ce que vous acceptez de laisser lire, pas tout ce que vous possédez. Le site ne peut pas lire vos fichiers ni vos notes, sauf ceux que vous choisissez ou glissez dans la page.',
        ],
      },
      google: {
        id: 'google',
        title: 'Google : Gmail, Drive, Agenda, Contacts',
        paragraphs: [
          'Cela permet à l’assistant de chercher dans vos e-mails, lire vos Docs, consulter votre agenda et retrouver un contact. Vous donnez votre accord une fois, sur une page Google dans votre propre navigateur. Votre connexion Google est gardée par l’ordinateur de l’hôte, dans le dossier qui n’est qu’à vous, parce que c’est là que tourne l’assistant.',
        ],
        steps: [
          'D’abord, envoyez à l’hôte l’adresse e-mail du compte Google à utiliser, si ce n’est pas celui de votre connexion. Pendant ce projet pilote, Google ne laisse entrer que les comptes d’une liste : l’hôte doit ajouter le vôtre. Attendez son feu vert.',
          'Ouvrez les réglages (Settings) et, dans la section Google, appuyez sur « Connect Google ». La discussion vide a le même bouton.',
          'Google s’ouvre dans votre navigateur. Choisissez votre compte. Google peut avertir que l’application n’est pas validée : c’est normal pendant le pilote, choisissez « Avancé » puis « Continuer ».',
          'Si Google affiche une liste de cases, cochez seulement les services que l’assistant peut utiliser. Il ne peut pas atteindre les autres.',
          'Revenez à cette page. Les réglages indiquent maintenant que Google est connecté.',
        ],
        note: 'Pendant le pilote, Google vous demande de vous reconnecter tous les 7 jours. Quand l’assistant dit qu’il ne joint plus Google, appuyez de nouveau sur « Connect Google ».',
      },
      tools: {
        id: 'tools',
        title: 'Quels outils tournent où',
        paragraphs: ['L’assistant ne peut utiliser qu’une liste fixe d’outils. Sur le site, il tourne sur le portable de l’hôte, dans un dossier isolé qui est le sien pour votre connexion, et il appelle ceux-ci :'],
        bullets: [
          'Sur le portable de l’hôte, dans votre dossier : la lecture d’un document joint, la comparaison de deux versions d’un document, une calculatrice, une étape de « réflexion », et votre connexion Google, qui y est gardée. Votre navigateur ne peut atteindre vos propres fichiers que s’ils sont choisis ou glissés dans la page.',
          'Sur les ordinateurs de l’hôte : le modèle qui écrit les réponses, et la recherche web, qui passe par le service de recherche de l’hôte via la porte. La porte donne aussi un accès en lecture seule aux pages que l’hôte a partagées (méthodes d’écriture et de recherche) et au web.',
          'Dans votre compte Google, via votre connexion : Gmail permet de chercher, lire, déplacer vers un libellé ou archiver, et écrire un brouillon (pas d’envoi, pas de suppression, pas de nouveau libellé). Drive, Docs, Agenda et Contacts se lisent ; quelques écritures sont permises, aucune ne supprime : enregistrer un nouveau Doc, ajouter à un Doc ou y remplacer un passage, déplacer un fichier dans un dossier « Assistant bin », ajouter un événement sans invités.',
          'Nulle part : il n’y a pas de ligne de commande, et rien ne peut modifier les fichiers de votre propre appareil. Le site ne peut pas lire un coffre Obsidian ; l’application de bureau pour invités fait tourner ses outils sur votre propre ordinateur.',
        ],
        note: 'Après avoir lu quelque chose venu de l’extérieur (un e-mail, un Doc partagé, une page web), l’assistant vous demande, dans un panneau Approvals, avant toute étape qui pourrait faire sortir du texte vers quelqu’un d’autre. N’approuvez que ce que vous avez demandé.',
      },
      googleAgain: ['Ouvrez la carte de la source dans Data Sources et reconnectez-vous.', 'Ouvrez les réglages (Settings) et appuyez de nouveau sur « Connect Google ».'],
    },
  },
};

/** The guide as the website shows it: no source choice, no Tailscale, no vault or Data Sources page, and the assistant on the host's laptop. */
function webGuide(lang: Lang, base: GuideText): GuideText {
  const w = WEB_WORDS[lang];
  const a = w.app;
  const swap = (text: string, [from, to]: [string, string]) => text.replace(from, to);
  const WEB_GUIDE_DROPPED = ['source', 'obsidian', 'paste', 'others', 'update'];
  const sections = {
    guide: base.sections.guide
      .filter((s) => !WEB_GUIDE_DROPPED.includes(s.id))
      .map((s): Section => {
        if (s.id === 'what') return { ...s, paragraphs: s.paragraphs!.map((p) => swap(p, a.whatReach)), note: a.whatNote };
        if (s.id === 'can') return { ...s, bullets: s.bullets!.map((b) => swap(b, a.canNotes)) };
        if (s.id === 'never') return { ...s, paragraphs: s.paragraphs!.map((p) => swap(p, a.neverNotes)) };
        if (s.id === 'connect') return a.connect;
        if (s.id === 'google') return a.google;
        return s;
      })
      .flatMap((s) => (s.id === 'never' ? [s, w.provenance] : [s])),
    technical: base.sections.technical
      .filter((s) => s.id !== 'obsidian-tech')
      .map((s) => {
        if (s.id === 'door') return { ...s, paragraphs: w.door };
        if (s.id === 'tools') return a.tools;
        if (s.id === 'data') return w.data;
        if (s.id === 'google-tech') return { ...s, bullets: s.bullets!.map((b) => swap(b, a.googleAgain)) };
        if (s.id === 'trouble') {
          const steps = (s.steps ?? []).map((x, i) => (i === 0 ? w.troubleSignIn : i === 4 ? w.troubleList : x));
          return { ...s, steps: steps.filter((_, i) => i !== 1) };
        }
        return s;
      }),
  };
  return { ...base, subtitle: a.subtitle, sections };
}

/** The guide for this build: `web` is webBuild(); the phone and desktop apps keep GUIDE_TEXT as is. */
export function guideText(lang: Lang, web: boolean): GuideText {
  return web ? webGuide(lang, GUIDE_TEXT[lang]) : GUIDE_TEXT[lang];
}

/** The saved choice, else the browser's language (anything French gives French). */
export function pickLang(saved: string | null, browser: string | undefined): Lang {
  if (saved === 'en' || saved === 'fr') return saved;
  return (browser ?? '').toLowerCase().startsWith('fr') ? 'fr' : 'en';
}

export const GUIDE_LANG_KEY = 'guest-guide-lang';

/** The language the guest picked in the guide, else the browser's. */
export function savedLang(): Lang {
  let saved: string | null = null;
  try {
    saved = localStorage.getItem(GUIDE_LANG_KEY);
  } catch {
    // storage can be blocked; the browser language decides
  }
  return pickLang(saved, typeof navigator === 'undefined' ? undefined : navigator.language);
}
