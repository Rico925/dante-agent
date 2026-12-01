// Dante global mic hotkey: Ctrl+Option+A -> POST http://localhost:8765/mic_push
// Carbon RegisterEventHotKey works globally without Accessibility permission.
import Carbon.HIToolbox
import Foundation

func hotKeyHandler(_ _: EventHandlerCallRef?, _ event: EventRef?, _ _: UnsafeMutableRawPointer?) -> OSStatus {
    guard let event = event else { return noErr }
    var hk = EventHotKeyID()
    GetEventParameter(event, EventParamName(kEventParamDirectObject),
                      EventParamType(typeEventHotKeyID), nil,
                      MemoryLayout<EventHotKeyID>.size, nil, &hk)
    if hk.id == 1 {
        var req = URLRequest(url: URL(string: "http://localhost:8765/mic_push")!)
        req.httpMethod = "POST"
        req.timeoutInterval = 2
        URLSession.shared.dataTask(with: req).resume()
    }
    return noErr
}

var eventType = EventTypeSpec(eventClass: OSType(kEventClassKeyboard),
                              eventKind: UInt32(kEventHotKeyPressed))
let callback: EventHandlerUPP = { _, event, _ in hotKeyHandler(nil, event, nil) }
InstallEventHandler(GetApplicationEventTarget(), callback, 1, &eventType, nil, nil)
var hkRef: EventHotKeyRef?
// controlKey | optionKey modifier; kVK_ANSI_A = 0
RegisterEventHotKey(UInt32(kVK_ANSI_A), UInt32(controlKey | optionKey),
                    EventHotKeyID(signature: OSType(0x44615441), id: 1),
                    GetApplicationEventTarget(), 0, &hkRef)
dispatchMain()
