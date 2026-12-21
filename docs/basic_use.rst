Basic Use
=========

Installation
------------

The first step is to install jsondiff, if you haven't already

``pip install jsondiff``

Replacing a whole value
-----------------------

The default ``compact`` syntax describes a change item by item only while the two values still
share something. Once nothing is left in common, it writes the new value as a whole replacement
so emptying a list gives the empty list::

    >>> from jsondiff import diff
    >>> diff(['a', 'b', 'c'], ['a'])
    {delete: [2, 1]}
    >>> diff(['a', 'b', 'c'], [])
    []

Both diffs patch correctly. A dict that is replaced whole is wrapped in ``replace``, because a bare
``{}`` would read as "no change"::

    >>> diff({'a': 30}, {})
    {replace: {}}

To get every removed item listed, use the ``explicit`` or ``symmetric`` syntax::

    >>> diff(['a', 'b', 'c'], [], syntax='explicit')
    {delete: [2, 1, 0]}

Patching and reversing
----------------------

``jsondiff.diff`` returns a diff, and ``patch`` applies it::

    >>> import jsondiff
    >>> differ = jsondiff.JsonDiffer()
    >>> differ.patch({'x': 1, 'y': 2}, differ.diff({'x': 1, 'y': 2}, {'x': 1}))
    {'x': 1}

``unpatch`` turns a patched structure back into the original. It needs the diff to say what each
change replaced, and the default ``compact`` syntax leaves that out for a removed or added key and
for a replaced value; there it can only reverse a diff that records nothing, a list's inserted items and a
set's added or discarded members, and it raises ``ValueError`` naming what the diff no longer holds.
Use ``syntax='symmetric'`` when a diff has to be reversible::

    >>> differ = jsondiff.JsonDiffer(syntax='symmetric')
    >>> a, b = {'x': 1, 'y': 2}, {'x': 1}
    >>> differ.unpatch(b, differ.diff(a, b))
    {'x': 1, 'y': 2}
