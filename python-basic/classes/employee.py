class Employee:
    __id: int
    __name: str
    __address:str

    def __init__(self, id, name, address):
        self.__id = id
        self.__name = name
        self.__address = address

    def display(self):
        print(self.__id)
        print(self.__name)
        print(self.__address)

    # --- Getters ---
    def get_id(self):
        return self.__id

    def get_name(self):
        return self.__name

    def get_address(self):
        return self.__address


# employee = Employee(100, "Birudeo", "DSK Pune")

# employee.display()

# print(employee.get_address())
# print(employee.get_name())