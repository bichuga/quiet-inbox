"""Quiet Inbox prompts with a shared layout and keyboard behavior."""
import tkinter as tk


def _prompt(title, message, *, parent, accept, cancel=None, show=None, caution=False):
    if parent.state() == 'iconic':
        parent.deiconify()
        parent.update_idletasks()
    window = tk.Toplevel(parent, bg='#f4f5fb')
    window.withdraw()
    window.title('Quiet Inbox')
    window.transient(parent)
    window.resizable(False, False)
    result = None

    def finish(value=None):
        nonlocal result
        result = value
        window.destroy()

    box = tk.Frame(window, bg='#f4f5fb', padx=24, pady=20)
    box.pack()
    tk.Label(box, text=title, font=('Segoe UI', 16, 'bold'), fg='#171833', bg=box['bg'],
             wraplength=410, justify='left').pack(anchor='w')
    tk.Label(box, text=message, font=('Segoe UI', 11), fg='#535773', bg=box['bg'],
             wraplength=410, justify='left').pack(anchor='w', pady=(10, 16))
    entry = None
    if show is not None:
        entry = tk.Entry(box, show=show, font=('Segoe UI', 12))
        entry.pack(fill='x', pady=(0, 14))
    actions = tk.Frame(box, bg=box['bg'])
    actions.pack(fill='x')
    primary = tk.Button(actions, text=accept, command=lambda: finish(entry.get() if entry else True),
                        font=('Segoe UI', 10, 'bold'), padx=14, pady=6, bd=0,
                        bg='#b42b49' if caution else '#5142bc', fg='white')
    primary.pack(side='right')
    secondary = None
    if cancel:
        secondary = tk.Button(actions, text=cancel, command=finish, font=('Segoe UI', 10),
                              padx=14, pady=6, bd=0, bg='#e8e5f8')
        secondary.pack(side='right', padx=(0, 8))
    window.protocol('WM_DELETE_WINDOW', finish)
    window.bind('<Escape>', lambda event: finish())
    window.bind('<Return>', lambda event: (secondary.invoke() if secondary and window.focus_get() is secondary
                                          else primary.invoke()))
    parent.update_idletasks()
    width, height = window.winfo_reqwidth(), window.winfo_reqheight()
    x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
    window.geometry(f'+{max(0, x)}+{max(0, y)}')
    window.deiconify()
    window.update_idletasks()
    window.grab_set()
    (entry or secondary or primary).focus_force()
    window.wait_window()
    return result


def askyesno(title, message, *, parent, default='no', icon=None, accept='Continue', cancel='Cancel'):
    return bool(_prompt(title, message, parent=parent, accept=accept, cancel=cancel, caution=icon == 'warning'))


def showinfo(title, message, *, parent):
    _prompt(title, message, parent=parent, accept='OK')


showwarning = showerror = showinfo


def askstring(title, message, *, parent, show=''):
    return _prompt(title, message, parent=parent, accept='Sign in', cancel='Cancel', show=show)
