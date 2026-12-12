// Explicit adapter for UnityEngine.UI.InputField.ProcessEvent.
// This is not a virtual keyboard, OS input injector, transport host, or form submitter.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.Scripting;
using UnityEngine.UI;

namespace GreaDevelopment.LegacyUiText
{
    public static class GreaDevelopmentLegacyUiText
    {
        public const string Backend = "unity-ugui-key-event/1";
        public const string ReceiptContract = "grea-development-legacy-ui-text-receipt/1";
        const int MaxActions = 64;
        const int MaxTextUnits = 256;
        const int MaxTotalTextUnits = 512;

        [Serializable]
        public sealed class LegacyUiTextAction
        {
            public string operation;
            public string text;
        }

        [Serializable]
        public sealed class Receipt
        {
            public int schemaVersion = 1;
            public string contract = ReceiptContract;
            public string backend = Backend;
            public string status;
            public string errorCode;
            // Number of ProcessEvent calls completed, not accepted characters or submitted form data.
            public int processedEventCount;
            public string requestTextSha256;
            public string fieldEntityId;
        }

        /// <summary>
        /// Feed bounded key events through the selected, focused uGUI InputField's own ProcessEvent path.
        /// The caller must separately gate this helper behind an explicit trusted development capability.
        /// A processed event does not imply that the field accepted the character or that any page was submitted.
        /// </summary>
        public static string FieldIdentity(InputField field)
        {
#if UNITY_6000_6_OR_NEWER
            if (field == null) return "";
            ulong rawEntityId = EntityId.ToULong(field.GetEntityId());
            return rawEntityId == 0 ? "" : rawEntityId.ToString("x16", CultureInfo.InvariantCulture);
#else
            // Older Unity APIs cannot provide the complete EntityId. Never truncate or substitute a hash.
            return "";
#endif
        }

        public static Receipt Process(InputField field, string expectedEntityId,
            IReadOnlyList<LegacyUiTextAction> actions, Func<bool> cancelled = null)
        {
            var receipt = new Receipt
            {
                status = "blocked",
                errorCode = "INVALID_REQUEST",
                fieldEntityId = FieldIdentity(field)
            };

            string digest;
            int totalUnits;
            if (!ValidEntityId(expectedEntityId) || !ValidateActions(actions, out digest, out totalUnits))
                return receipt;
            receipt.requestTextSha256 = digest;

            if (field == null)
            {
                receipt.errorCode = "FIELD_IDENTITY_MISMATCH";
                return receipt;
            }
            if (String.IsNullOrEmpty(receipt.fieldEntityId))
            {
                receipt.errorCode = "ENTITY_ID_UNAVAILABLE";
                return receipt;
            }

            // This adapter is intentionally scoped to a macOS Player; the host remains responsible
            // for opt-in, channel ownership, cancellation, and physical-input takeover.
            if (Application.platform != RuntimePlatform.OSXPlayer)
            {
                receipt.errorCode = "PLATFORM_UNSUPPORTED";
                return receipt;
            }
            string fieldError = FieldError(field, expectedEntityId);
            if (fieldError != null)
            {
                receipt.errorCode = fieldError;
                return receipt;
            }

            try
            {
                // UnityEngine.Event in Unity 6000.6.2f1 does not implement IDisposable.
                // Reuse one event object for the command instead of disposing a nonexistent handle.
                var inputEvent = new Event();
                for (int i = 0; i < actions.Count; i++)
                {
                    LegacyUiTextAction action = actions[i];
                    if (action.operation == "text")
                    {
                        for (int j = 0; j < action.text.Length; j++)
                        {
                            fieldError = FieldError(field, expectedEntityId);
                            if (fieldError != null)
                            {
                                receipt.errorCode = fieldError;
                                return receipt;
                            }
                            inputEvent.type = EventType.KeyDown;
                            inputEvent.keyCode = KeyCode.None;
                            inputEvent.modifiers = EventModifiers.None;
                            inputEvent.character = action.text[j];
                            if (CheckCancelled(cancelled, receipt)) return receipt;
                            field.ProcessEvent(inputEvent);
                            receipt.processedEventCount++;
                            field.ForceLabelUpdate();
                        }
                    }
                    else if (action.operation == "select-all")
                    {
                        fieldError = FieldError(field, expectedEntityId);
                        if (fieldError != null)
                        {
                            receipt.errorCode = fieldError;
                            return receipt;
                        }
                        inputEvent.type = EventType.KeyDown;
                        inputEvent.keyCode = KeyCode.A;
                        inputEvent.character = '\0';
                        inputEvent.modifiers = EventModifiers.Command;
                        if (CheckCancelled(cancelled, receipt)) return receipt;
                        field.ProcessEvent(inputEvent);
                        receipt.processedEventCount++;
                        field.ForceLabelUpdate();
                    }
                    else // backspace
                    {
                        fieldError = FieldError(field, expectedEntityId);
                        if (fieldError != null)
                        {
                            receipt.errorCode = fieldError;
                            return receipt;
                        }
                        inputEvent.type = EventType.KeyDown;
                        inputEvent.keyCode = KeyCode.Backspace;
                        inputEvent.character = '\0';
                        inputEvent.modifiers = EventModifiers.None;
                        if (CheckCancelled(cancelled, receipt)) return receipt;
                        field.ProcessEvent(inputEvent);
                        receipt.processedEventCount++;
                        field.ForceLabelUpdate();
                    }
                }
            }
            catch
            {
                receipt.status = "blocked";
                receipt.errorCode = "PROCESS_EVENT_FAILED";
                return receipt;
            }

            receipt.status = "processed";
            receipt.errorCode = "";
            return receipt;
        }

        // Entry points for a host that binds this helper by reflection so that it still compiles without it (the
        // play probe). The field is the InputField on `target`; every check of Process still applies, and the
        // receipt comes back in its JsonUtility form. Key actions carry a null or empty text.
        [Preserve]
        public static string TargetIdentity(GameObject target)
        {
            return FieldIdentity(target == null ? null : target.GetComponent<InputField>());
        }

        [Preserve]
        public static string ProcessTarget(GameObject target, string expectedEntityId, string[] operations, string[] texts)
        {
            var actions = new List<LegacyUiTextAction>();
            if (operations != null && texts != null && operations.Length == texts.Length)
                for (int i = 0; i < operations.Length; i++)
                    actions.Add(new LegacyUiTextAction { operation = operations[i], text = String.IsNullOrEmpty(texts[i]) ? null : texts[i] });
            var field = target == null ? null : target.GetComponent<InputField>();
            return JsonUtility.ToJson(Process(field, expectedEntityId, actions));
        }

        static bool CheckCancelled(Func<bool> cancelled, Receipt receipt)
        {
            if (cancelled == null) return false;
            try
            {
                if (!cancelled()) return false;
                receipt.status = "blocked";
                receipt.errorCode = "COMMAND_CANCELLED";
                return true;
            }
            catch
            {
                receipt.status = "blocked";
                receipt.errorCode = "CANCELLATION_CHECK_FAILED";
                return true;
            }
        }

        static string FieldError(InputField field, string expectedEntityId)
        {
            if (field == null)
                return "FIELD_IDENTITY_MISMATCH";
            string actualEntityId = FieldIdentity(field);
            if (String.IsNullOrEmpty(actualEntityId)) return "ENTITY_ID_UNAVAILABLE";
            if (!String.Equals(actualEntityId, expectedEntityId, StringComparison.Ordinal))
                return "ENTITY_IDENTITY_MISMATCH";
            if (!field.isActiveAndEnabled || !field.gameObject.activeInHierarchy || !field.IsActive() || !field.IsInteractable())
                return "FIELD_UNAVAILABLE";
            if (field.readOnly)
                return "FIELD_READ_ONLY";
            if (field.inputType == InputField.InputType.Password)
                return "PASSWORD_FIELD";
            var eventSystem = EventSystem.current;
            if (eventSystem == null || eventSystem.currentSelectedGameObject != field.gameObject)
                return "FIELD_NOT_SELECTED";
            if (!field.isFocused)
                return "FIELD_NOT_FOCUSED";
            return null;
        }

        static bool ValidEntityId(string value)
        {
            if (String.IsNullOrEmpty(value) || value.Length != 16 || value == "0000000000000000")
                return false;
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
            }
            return true;
        }

        static bool ValidateActions(IReadOnlyList<LegacyUiTextAction> actions, out string textSha256, out int totalUnits)
        {
            textSha256 = "";
            totalUnits = 0;
            if (actions == null || actions.Count < 1 || actions.Count > MaxActions)
                return false;
            var joinedText = new StringBuilder();
            bool firstText = true;
            for (int i = 0; i < actions.Count; i++)
            {
                LegacyUiTextAction action = actions[i];
                if (action == null || action.operation == null)
                    return false;
                if (action.operation == "text")
                {
                    if (String.IsNullOrEmpty(action.text) || action.text.Length > MaxTextUnits)
                        return false;
                    for (int j = 0; j < action.text.Length; j++)
                    {
                        char value = action.text[j];
                        if (Char.IsControl(value) || Char.IsSurrogate(value))
                            return false;
                    }
                    totalUnits += action.text.Length;
                    if (totalUnits > MaxTotalTextUnits)
                        return false;
                    if (!firstText) joinedText.Append('\0');
                    joinedText.Append(action.text);
                    firstText = false;
                }
                else if (action.operation == "select-all" || action.operation == "backspace")
                {
                    if (!String.IsNullOrEmpty(action.text))
                        return false;
                }
                else
                    return false;
            }
            using (var sha = SHA256.Create())
            {
                byte[] bytes = sha.ComputeHash(Encoding.UTF8.GetBytes(joinedText.ToString()));
                var result = new StringBuilder(bytes.Length * 2);
                for (int i = 0; i < bytes.Length; i++) result.Append(bytes[i].ToString("x2"));
                textSha256 = result.ToString();
            }
            return true;
        }
    }
}
