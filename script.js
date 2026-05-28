const sendBtn =
document.getElementById("sendBtn");

const userInput =
document.getElementById("userInput");

const chatBox =
document.getElementById("chatBox");

const clearBtn =
document.getElementById("clearBtn");

const micBtn =
document.getElementById("micBtn");

const themeBtn =
document.getElementById("themeBtn");

const downloadBtn =
document.getElementById("downloadBtn");


// Load saved chat
window.onload = () => {

    const savedChat =
    localStorage.getItem(
        "chatHistory"
    );

    if(savedChat){

        chatBox.innerHTML =
        savedChat;
    }

};


// Send Button
sendBtn.addEventListener(
    "click",
    sendMessage
);


// Enter Key Support
userInput.addEventListener(
    "keypress",
    (e) => {

        if(e.key === "Enter"){
            sendMessage();
        }

    }
);


// Theme Toggle
themeBtn.addEventListener(
    "click",
    () => {

        document.body
        .classList.toggle(
            "dark-mode"
        );

    }
);


// Clear Chat
clearBtn.addEventListener(
    "click",
    () => {

        chatBox.innerHTML = `
        <div class="bot-message">
            👋 Chat cleared successfully!
            <span class="time">
                ${getTime()}
            </span>
        </div>
        `;

        saveChat();

    }
);


// Voice Input
micBtn.addEventListener(
    "click",
    () => {

        if(
            !(
                "webkitSpeechRecognition"
                in window
            )
        ){

            alert(
                "Speech recognition not supported"
            );

            return;
        }

        const recognition =
        new webkitSpeechRecognition();

        recognition.lang =
        "en-US";

        recognition.start();

        recognition.onresult =
        (event) => {

            userInput.value =
            event.results[0][0]
            .transcript;

        };

    }
);


// Download Chat
downloadBtn.addEventListener(
    "click",
    () => {

        const chatContent =
        chatBox.innerText;

        const blob =
        new Blob(
            [chatContent],
            {
                type:"text/plain"
            }
        );

        const a =
        document.createElement(
            "a"
        );

        a.href =
        URL.createObjectURL(
            blob
        );

        a.download =
        "chat-history.txt";

        a.click();
    }
);


// Quick Suggestion Buttons
function quickQuestion(question){

    userInput.value =
    question;

    sendMessage();
}


// Main Function
async function sendMessage(){

    const message =
    userInput.value.trim();

    if(message === ""){
        return;
    }

    // USER MESSAGE
    const userDiv =
    document.createElement("div");

    userDiv.classList.add(
        "user-message"
    );

    userDiv.innerHTML = `
        🧑 ${message}
        <span class="time">
            ${getTime()}
        </span>
    `;

    chatBox.appendChild(
        userDiv
    );

    userInput.value = "";

    // Typing Effect
    const botDiv =
    document.createElement("div");

    botDiv.classList.add(
        "bot-message"
    );

    botDiv.innerHTML =
    "🤖 Typing...";

    chatBox.appendChild(
        botDiv
    );

    scrollChat();

    try{

        const response =
        await fetch(
            "https://dummyjson.com/quotes/random"
        );

        const data =
        await response.json();

        setTimeout(() => {

            botDiv.innerHTML = `
                🤖 ${data.quote}
                <span class="time">
                    ${getTime()}
                </span>
            `;

            saveChat();
            scrollChat();

        }, 800);

    }

    catch(error){

        botDiv.innerHTML = `
            ❌ Failed to respond
            <span class="time">
                ${getTime()}
            </span>
        `;

        console.error(error);
    }

    saveChat();
}


// Save Chat
function saveChat(){

    localStorage.setItem(
        "chatHistory",
        chatBox.innerHTML
    );

}


// Auto Scroll
function scrollChat(){

    chatBox.scrollTop =
    chatBox.scrollHeight;

}


// Time Function
function getTime(){

    const now =
    new Date();

    return now.toLocaleTimeString(
        [],
        {
            hour:"2-digit",
            minute:"2-digit"
        }
    );

}