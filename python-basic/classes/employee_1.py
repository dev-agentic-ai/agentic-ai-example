class Employee:
    def __init__(self, id, name, address):
        self.__id = id
        self.__name = name
        self.__address = address

    # Read-only property for id (no setter)
    @property
    def id(self):
        return self.__id

    # Getter for address
    @property
    def address(self):
        return self.__address

    # Setter for address
    @address.setter
    def address(self, new_address):
        if not new_address.strip():
            raise ValueError("Address cannot be empty")
        self.__address = new_address


employee = Employee(100, "Birudeo", "DSK Pune")

# Calls the @property getter automatically
print(employee.address)          # Output: DSK Pune

# Calls the @address.setter automatically
employee.address = "Baner, Pune"
print(employee.address)          # Output: Baner, Pune

print(employee.id)
