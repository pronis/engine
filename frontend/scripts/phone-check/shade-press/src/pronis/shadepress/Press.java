package pronis.shadepress;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import java.util.ArrayList;
import java.util.List;

/**
 * Presses one button of one notification in the open shade, by accessibility node, never by screen
 * coordinates: `uiautomator dump` of the shade can lag the screen, and a tap at its bounds lands on
 * another app's notification. Finds the notification row holding a title that starts with `title`,
 * expands that row if the button is folded away, and clicks the button labelled `label` inside it.
 * Usage: adb shell am instrument -w -e title "Approve web_search?" -e label Deny pronis.shadepress/.Press
 * Prints result=pressed | result=not on screen (scroll the shade, ask again) | result=not found: ... | result=click refused.
 */
public class Press extends Instrumentation {
  private Bundle args;

  @Override
  public void onCreate(Bundle arguments) {
    args = arguments;
    start();
  }

  @Override
  public void onStart() {
    Bundle out = new Bundle();
    try {
      out.putString("result", press(args.getString("title", ""), args.getString("label", "")));
    } catch (RuntimeException e) {
      out.putString("result", "error: " + e);
    }
    finish(Activity.RESULT_OK, out);
  }

  private String press(String title, String label) {
    if (title.isEmpty() || label.isEmpty()) return "not found: -e title and -e label are required";
    UiAutomation ui = getUiAutomation();
    AccessibilityServiceInfo info = ui.getServiceInfo();
    info.flags |= AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS
        | AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS
        | AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS;
    ui.setServiceInfo(info);
    String seen = "no shade window";
    for (int attempt = 0; attempt < 6; attempt++) {
      boolean titled = false;
      for (AccessibilityNodeInfo root : roots(ui)) {
        if (root.getPackageName() == null || !"com.android.systemui".contentEquals(root.getPackageName())) continue;
        seen = "no row titled " + title;
        for (AccessibilityNodeInfo t : texts(root)) {
          if (t.getText() == null || !t.getText().toString().startsWith(title) || !t.isVisibleToUser()) continue;
          AccessibilityNodeInfo row = row(t);
          if (row == null) continue;
          titled = true;
          AccessibilityNodeInfo button = button(row, label);
          if (button != null) return button.performAction(AccessibilityNodeInfo.ACTION_CLICK) ? "pressed" : "click refused";
          seen = "row found, no " + label + " button after expanding";
          row.performAction(AccessibilityNodeInfo.ACTION_EXPAND);
        }
      }
      // The shade builds only the rows on screen: the caller scrolls it and asks again.
      if (!titled) return "not on screen";
      SystemClock.sleep(500);
    }
    return "not found: " + seen;
  }

  private static List<AccessibilityNodeInfo> roots(UiAutomation ui) {
    List<AccessibilityNodeInfo> roots = new ArrayList<>();
    for (AccessibilityWindowInfo w : ui.getWindows()) {
      AccessibilityNodeInfo r = w.getRoot();
      if (r != null) roots.add(r);
    }
    return roots;
  }

  // Every node with text, walked by hand: findAccessibilityNodeInfosByText misses the shade's rows.
  private static List<AccessibilityNodeInfo> texts(AccessibilityNodeInfo root) {
    List<AccessibilityNodeInfo> out = new ArrayList<>();
    List<AccessibilityNodeInfo> todo = new ArrayList<>();
    todo.add(root);
    while (!todo.isEmpty()) {
      AccessibilityNodeInfo n = todo.remove(todo.size() - 1);
      if (n == null) continue;
      if (n.getText() != null) out.add(n);
      for (int i = 0; i < n.getChildCount(); i++) todo.add(n.getChild(i));
    }
    return out;
  }

  // The nearest notification row: a card inside a group is its own row.
  private static AccessibilityNodeInfo row(AccessibilityNodeInfo node) {
    for (AccessibilityNodeInfo n = node.getParent(); n != null; n = n.getParent()) {
      String id = n.getViewIdResourceName();
      if (id != null && id.endsWith("/expandableNotificationRow")) return n;
    }
    return null;
  }

  private static AccessibilityNodeInfo button(AccessibilityNodeInfo row, String label) {
    for (AccessibilityNodeInfo n : texts(row)) {
      if (n.getText() != null && label.equalsIgnoreCase(n.getText().toString()) && n.isClickable() && n.isVisibleToUser()) return n;
    }
    return null;
  }
}
