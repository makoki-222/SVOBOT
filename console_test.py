from appeal_generator import AppealGenerator
from config import TEMPLATES_PATH
from dialog import DialogManager

CHAT_ID = 1


def print_action(generator, action):
    if action.type == "send_buttons":
        print(f"БОТ: {action.text}")
        for b in action.buttons:
            print(f"  [{b['payload']}] {b['text']}")
    elif action.type == "send_text":
        print(f"БОТ: {action.text}")
    elif action.type == "send_document":
        print(f"БОТ: {action.text}")
        print(generator.preview(action.template_id, action.data))
    if action.show_restart:
        print("  [__restart__] Начать заново")
    if action.show_back:
        print("  [__back__] Назад")


def route_input(dialog, action, user_input):
    if user_input in ("/start", "__restart__"):
        return dialog.start(CHAT_ID)
    if user_input == "__back__":
        return dialog.handle_back(CHAT_ID)
    if user_input == "/revoke":
        return dialog.revoke(CHAT_ID)
    if user_input == "/cancel":
        return dialog.cancel(CHAT_ID)
    if any(button["payload"] == user_input for button in (action.buttons or [])):
        return dialog.handle_callback(CHAT_ID, user_input)
    return dialog.handle_text(CHAT_ID, user_input)


def main():
    generator = AppealGenerator(TEMPLATES_PATH)
    dialog = DialogManager(generator)
    action = dialog.start(CHAT_ID)
    print_action(generator, action)

    while True:
        try:
            user_input = input("\nВы: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if user_input.lower() in ("exit", "quit"):
            break
        action = route_input(dialog, action, user_input)
        print_action(generator, action)
        if action.type == "send_document":
            dialog.clear(CHAT_ID, forget_consent=True)
        if CHAT_ID not in dialog.sessions:
            print("\n(диалог завершён)")
            action = dialog.start(CHAT_ID)
            print_action(generator, action)


if __name__ == "__main__":
    main()
